"""自然语言整理模块。

- 有课程大模型凭据时调用 /chat/completions，要求模型只输出 JSON；
- 没有凭据时使用离线替身（规则解析）演示同一套整理流程；
- 无论哪种方式，整理结果都要回台账校验，且只做预填，不直接写入账目；
- 整理失败一律返回 ok=False，不会被当成成功。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from . import service
from .config import provider_config

MAX_TEXT = 500

_ASSET_RE = re.compile(r"(DK|MT|RB|WK|UG|TH|US|LS)[-\s]?(\d{2})", re.IGNORECASE)

# 型号/名称线索，只用于提示候选，绝不直接当作资产编号。
_MODEL_HINTS = (
    ("esp32", "ESP32"),
    ("ut33d", "UT33D"),
    ("dht22", "DHT22"),
    ("hc-sr04", "HC-SR04"),
    ("hc sr04", "HC-SR04"),
    ("gl5528", "GL5528"),
    ("yanshee", "Yanshee"),
    ("ugot", "uGOT"),
    ("万用表", "万用表"),
    ("悟空", "悟空"),
    ("人形机器人", "人形机器人"),
    ("开发板", "开发板"),
    ("超声波", "超声波"),
    ("光敏", "光敏"),
    ("温湿度", "温湿度"),
)


@dataclass
class Extraction:
    ok: bool
    provider: str  # "llm" 或 "offline"
    action: str = "borrow"
    asset_id: str | None = None
    borrower: str | None = None
    purpose: str = ""
    due_date: str | None = None
    candidates: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    error: str = ""
    raw: str = ""
    model_hint: str | None = None


def provider_status() -> dict:
    cfg = provider_config()
    return {
        "configured": cfg["configured"],
        "model": cfg["model"],
        "base_url": cfg["base_url"],
    }


def extract(text, conn, base_date=None, use_llm=None, timeout: int = 40) -> Extraction:
    """把一句自然语言整理成借用草稿，返回前已做台账校验。"""
    raw = (text or "").strip()
    base = base_date or date.today()
    if isinstance(base, datetime):
        base = base.date()

    if not raw:
        return Extraction(False, "offline", error="请先粘贴或输入同学的原话。", raw=raw)
    if len(raw) > MAX_TEXT:
        return Extraction(
            False,
            "offline",
            error=f"原话超过 {MAX_TEXT} 字，请只保留本次借用相关的一两句话。",
            raw=raw,
        )

    if use_llm is None:
        use_llm = provider_status()["configured"]
    provider = "llm" if use_llm else "offline"

    if use_llm:
        try:
            data = _call_llm(raw, base, service.list_devices(conn), timeout=timeout)
        except Exception as exc:  # noqa: BLE001 - 任何调用问题都按整理失败处理
            return Extraction(
                False,
                provider,
                error=f"大模型调用未完成：{exc}。本次没有产生任何借出记录。",
                raw=raw,
            )
        result = _from_llm(data, raw, base)
    else:
        result = _offline_parse(raw, base, conn)

    _ground(result, conn, raw)
    return result


def _from_llm(data, raw: str, base: date) -> Extraction:
    if not isinstance(data, dict):
        return Extraction(
            False, "llm", error="大模型没有返回可解析的 JSON，按整理失败处理。", raw=raw
        )

    ext = Extraction(True, "llm", raw=raw)
    asset_text = str(data.get("asset_id") or "").strip()
    if asset_text:
        normalized = _normalize_asset_id(asset_text)
        if normalized:
            ext.asset_id = normalized
        else:
            ext.model_hint = asset_text
    borrower = str(data.get("borrower") or "").strip()
    ext.borrower = borrower or None
    ext.purpose = str(data.get("purpose") or "").strip()

    due_raw = data.get("due_date")
    if due_raw not in (None, "", "null"):
        parsed = _parse_date_text(str(due_raw), base)
        if parsed:
            ext.due_date = parsed.isoformat()
        else:
            ext.notes.append(
                f"大模型给出的归还日“{due_raw}”无法识别，已留空，请手动填写。"
            )
    return ext


def _ground(ext: Extraction, conn, text: str) -> None:
    # 已有失败原因要保留，不能被后续补充说明覆盖。
    problems = [] if ext.ok else ([ext.error] if ext.error else [])

    if conn is None:
        problems.append("没有台账连接，无法校验资产编号，按整理失败处理。")
        ext.ok = False
        ext.error = " ".join(problems)
        return

    if ext.asset_id:
        try:
            service.get_device(conn, ext.asset_id)
        except service.BorrowError:
            bad = ext.asset_id
            ext.asset_id = None
            problems.append(f"整理出的资产编号 {bad} 不在设备台账中，不能作为借出依据。")
            ext.model_hint = ext.model_hint or _model_hint(text)
    else:
        if not ext.model_hint:
            ext.model_hint = _model_hint(text)
        candidates = _find_candidates(conn, ext.model_hint) if ext.model_hint else []
        ext.candidates = candidates
        if candidates:
            problems.append(
                f"原话只提到型号/名称，台账中有 {len(candidates)} 台相同设备："
                f"{'、'.join(candidates)}。请按实物贴纸上的资产编号选择，不能按型号直接借出。"
            )
        else:
            problems.append("未能从原话中整理出资产编号，请手动选择。")

    if not ext.borrower:
        problems.append("未能确定借用人，请手动填写。")

    ext.ok = not problems
    ext.error = " ".join(dict.fromkeys(problems))


def _find_candidates(conn, hint: str) -> list[str]:
    like = f"%{hint}%"
    rows = conn.execute(
        "SELECT asset_id FROM devices WHERE model LIKE ? OR name LIKE ? ORDER BY asset_id",
        (like, like),
    ).fetchall()
    return [r["asset_id"] for r in rows]


def _normalize_asset_id(text: str) -> str | None:
    m = _ASSET_RE.search(text)
    return f"{m.group(1).upper()}-{m.group(2)}" if m else None


def _model_hint(text: str) -> str | None:
    lowered = text.lower()
    for needle, hint in _MODEL_HINTS:
        if needle in lowered:
            return hint
    return None


def _purpose(text: str, conn) -> str:
    try:
        rows = conn.execute(
            "SELECT DISTINCT purpose FROM loans WHERE purpose <> ''"
        ).fetchall()
    except Exception:  # noqa: BLE001 - 台账不可用时只是少一个预填字段
        return ""
    for purpose in sorted((r[0] for r in rows), key=len, reverse=True):
        if purpose and purpose in text:
            return purpose
    return ""


def _looks_like_return(text: str) -> bool:
    return bool(
        re.search(r"已还|归还|放回|送回|还了|放在|送到|送过去|在柜|桌边|值班台", text)
    )


def _parse_date_text(text: str, base: date) -> date | None:
    m = re.search(r"(20\d{2})\s*[-/]\s*(\d{1,2})\s*[-/]\s*(\d{1,2})", text)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None

    m = re.search(r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]?", text)
    if m:
        try:
            return date(base.year, int(m.group(1)), int(m.group(2)))
        except ValueError:
            return None

    for word, offset in (("大后天", 3), ("后天", 2), ("明天", 1), ("今天", 0)):
        if word in text:
            return base + timedelta(days=offset)

    m = re.search(r"(下|本|这)?\s*周\s*([一二三四五六日天])", text)
    if m:
        prefix, day_char = m.group(1), m.group(2)
        target = "一二三四五六日天".index(day_char)
        if prefix == "下":
            delta = (7 - base.weekday()) + target
        else:
            delta = (target - base.weekday()) % 7
        return base + timedelta(days=delta)
    return None


def _offline_parse(text: str, base: date, conn) -> Extraction:
    ext = Extraction(True, "offline", raw=text)

    ids: list[str] = []
    for m in _ASSET_RE.finditer(text):
        aid = f"{m.group(1).upper()}-{m.group(2)}"
        if aid not in ids:
            ids.append(aid)
    if ids:
        ext.asset_id = ids[-1]
        if len(ids) > 1:
            ext.notes.append(
                "原话出现多个编号："
                + "、".join(ids)
                + f"；已按最后提到的 {ids[-1]} 预填，请核对是否属于自我更正。"
            )
    else:
        ext.model_hint = _model_hint(text)
        if ext.model_hint:
            ext.notes.append(f"原话只提到“{ext.model_hint}”，没有给出资产编号。")

    m = re.match(r"^\s*([\u4e00-\u9fa5]{2,4})\s*[：:]", text)
    if m:
        ext.borrower = m.group(1)
    if not ext.borrower:
        for pattern in (
            r"我是([\u4e00-\u9fa5]{2,4})",
            r"^([\u4e00-\u9fa5]{2,4})(?:想|要|来|说|问|借|拿)",
            r"借给([\u4e00-\u9fa5]{2,4})",
            r"([\u4e00-\u9fa5]{2,4})同学",
        ):
            m = re.search(pattern, text.strip())
            if m and m.group(1) not in ("老师", "同学"):
                ext.borrower = m.group(1)
                break

    ext.purpose = _purpose(text, conn)

    parsed_due = _parse_date_text(text, base)
    if parsed_due:
        ext.due_date = parsed_due.isoformat()
    else:
        ext.notes.append("原话没有可识别的归还日，按“未约定”处理。")

    if _looks_like_return(text):
        ext.action = "return"
        ext.ok = False
        ext.error = "这段话看起来是归还或到柜信息；本模块只整理借出，请到“办理归还”按编号点收。"
    return ext


def _call_llm(text: str, base_date: date, assets: list[dict], timeout: int = 40) -> dict:
    cfg = provider_config()
    if not cfg["configured"]:
        raise RuntimeError("未配置课程大模型凭据")

    listing = "\n".join(
        f"{a['asset_id']} {a['name']} {a['model']}" for a in assets
    )
    system = (
        "你是实训室借还助手的“信息整理”模块，只做整理，不做借出决定。\n"
        "从学生原话中提取借出信息，输出且仅输出一个 JSON 对象，字段：\n"
        '{"asset_id": "形如 DK-01 的资产编号或 null", '
        '"borrower": "借用人化名或 null", '
        '"purpose": "用途或空字符串", "due_date": "YYYY-MM-DD 或 null"}\n'
        "规则：\n"
        "1. asset_id 必须来自下面台账，不能凭型号猜测；没有明确编号就填 null。\n"
        "2. 原话里如有“打错了”之类的自我更正，以更正后的编号为准。\n"
        "3. 不要杜撰借用人、用途或日期；找不到就填 null。\n"
        f"4. 业务日期是 {base_date.isoformat()}，相对日期据此换算。\n"
        f"台账（资产编号 名称 型号）：\n{listing}"
    )
    body = {
        "model": cfg["model"],
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": text},
        ],
        "temperature": 0,
    }
    request = Request(
        cfg["base_url"].rstrip("/") + "/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + cfg["api_key"],
        },
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            payload = json.load(response)
    except (HTTPError, URLError, OSError, ValueError) as exc:
        raise RuntimeError("网络或接口异常") from exc

    content = payload["choices"][0]["message"]["content"]
    if not isinstance(content, str):
        raise RuntimeError("接口返回内容不是文本")
    return _loads_json(content)


def _loads_json(content: str) -> dict:
    text = content.strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.MULTILINE).strip()
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        raise RuntimeError("接口没有返回 JSON")
    return json.loads(m.group(0))

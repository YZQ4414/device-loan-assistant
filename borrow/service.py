"""借出、归还与查询的业务规则。

规则要点：
- 资产编号认实物，型号可以重复，不能用型号代替编号。
- 借出与归还都以老师实际交付/点收的时间为准，点收前设备不能再次借出。
- 归还时必须核对实物编号，编号不一致不写入归还。
- 约定归还日可以留空；到期或口头声明都不等于已归还。
"""
from __future__ import annotations

from datetime import date, datetime


class BorrowError(Exception):
    """业务错误的基类，界面直接展示其文字。"""


class ValidationError(BorrowError):
    pass


class DeviceNotFound(BorrowError):
    pass


class DeviceNotAvailable(BorrowError):
    pass


class LoanNotFound(BorrowError):
    pass


class ReturnMismatch(BorrowError):
    pass


def normalize_asset(value) -> str:
    return str(value or "").strip().upper()


def parse_datetime(value, field: str = "时间") -> datetime:
    if isinstance(value, datetime):
        return value.replace(microsecond=0)
    text = str(value or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y/%m/%d %H:%M"):
        try:
            return datetime.strptime(text, fmt).replace(microsecond=0)
        except ValueError:
            continue
    raise ValidationError(f"{field}格式应为 YYYY-MM-DD HH:MM，收到：{value!r}")


def parse_date(value, field: str = "日期") -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValidationError(f"{field}格式应为 YYYY-MM-DD，收到：{value!r}")


def _fmt_dt(value: datetime) -> str:
    return value.strftime("%Y-%m-%d %H:%M")


def _fmt_date(value: date) -> str:
    return value.strftime("%Y-%m-%d")


def get_device(conn, asset_id) -> dict:
    asset = normalize_asset(asset_id)
    row = conn.execute("SELECT * FROM devices WHERE asset_id = ?", (asset,)).fetchone()
    if row is None:
        raise DeviceNotFound(f"设备台账中没有资产编号 {asset or '（空）'}。")
    return dict(row)


def list_devices(conn, keyword: str = "") -> list[dict]:
    kw = (keyword or "").strip()
    if kw:
        like = f"%{kw}%"
        rows = conn.execute(
            "SELECT * FROM devices WHERE asset_id LIKE ? OR name LIKE ? OR model LIKE ? "
            "ORDER BY asset_id",
            (like, like, like),
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM devices ORDER BY asset_id").fetchall()
    return [dict(r) for r in rows]


def get_loan(conn, loan_id) -> dict:
    row = conn.execute(
        "SELECT l.*, d.name, d.model, d.location "
        "FROM loans l JOIN devices d ON d.asset_id = l.asset_id WHERE l.id = ?",
        (loan_id,),
    ).fetchone()
    if row is None:
        raise LoanNotFound(f"没有编号为 {loan_id} 的借出记录。")
    return dict(row)


def active_loan(conn, asset_id) -> dict | None:
    row = conn.execute(
        "SELECT l.*, d.name, d.model FROM loans l "
        "JOIN devices d ON d.asset_id = l.asset_id "
        "WHERE l.asset_id = ? AND l.return_time IS NULL "
        "ORDER BY l.lend_time DESC, l.id DESC LIMIT 1",
        (normalize_asset(asset_id),),
    ).fetchone()
    return dict(row) if row else None


def lend(
    conn,
    *,
    asset_id,
    borrower,
    teacher,
    purpose: str = "",
    due_date=None,
    at=None,
    source: str = "ui",
    source_text: str | None = None,
) -> dict:
    """办理借出。调用前必须已确认实物编号，AI 整理结果只能作为预填。"""
    asset = normalize_asset(asset_id)
    get_device(conn, asset)

    borrower = (borrower or "").strip()
    if not borrower:
        raise ValidationError("请填写借用人（化名）。")
    teacher = (teacher or "").strip()
    if not teacher:
        raise ValidationError("请填写经手老师。")

    when = parse_datetime(at, "借出时间") if at else datetime.now().replace(microsecond=0)

    due: date | None = None
    if due_date not in (None, ""):
        due = parse_date(due_date, "约定归还日")
        if due < when.date():
            raise ValidationError("约定归还日不能早于借出日期；没有约定就留空。")

    opened = active_loan(conn, asset)
    if opened:
        raise DeviceNotAvailable(
            f"{asset} 尚未点收归还（借用人 {opened['borrower']}，借出 {opened['lend_time']}），"
            "不能再次借出。"
        )

    with conn:
        cur = conn.execute(
            "INSERT INTO loans (asset_id, borrower, purpose, lend_time, lend_teacher, due_date, "
            "source, source_text) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                asset,
                borrower,
                (purpose or "").strip(),
                _fmt_dt(when),
                teacher,
                _fmt_date(due) if due else None,
                source,
                source_text,
            ),
        )
        loan_id = cur.lastrowid
    return get_loan(conn, loan_id)


def return_loan(conn, *, loan_id, asset_id, teacher, at=None) -> dict:
    """点收归还。asset_id 是实际拿到的实物编号，必须与借出编号一致。"""
    loan = get_loan(conn, loan_id)
    if loan["return_time"]:
        raise ValidationError(f"这笔借出已在 {loan['return_time']} 点收，不能重复归还。")

    actual = normalize_asset(asset_id)
    if not actual:
        raise ValidationError("请填写实际点收的资产编号。")
    if actual != loan["asset_id"]:
        raise ReturnMismatch(
            f"点收编号不一致：这笔借出的是 {loan['asset_id']}，实际点收的是 {actual}。"
            "未写入归还，请翻看实物贴纸后再点收。"
        )

    teacher = (teacher or "").strip()
    if not teacher:
        raise ValidationError("请填写点收老师。")

    when = parse_datetime(at, "点收时间") if at else datetime.now().replace(microsecond=0)
    if when < parse_datetime(loan["lend_time"]):
        raise ValidationError("点收时间不能早于借出时间。")

    with conn:
        conn.execute(
            "UPDATE loans SET return_time = ?, return_teacher = ? WHERE id = ?",
            (_fmt_dt(when), teacher, loan_id),
        )
    return get_loan(conn, loan_id)


def return_by_asset(conn, *, asset_id, teacher, at=None) -> dict:
    opened = active_loan(conn, asset_id)
    if opened is None:
        raise ValidationError(f"{normalize_asset(asset_id)} 没有待归还的记录。")
    return return_loan(conn, loan_id=opened["id"], asset_id=asset_id, teacher=teacher, at=at)


def list_out(conn, today=None) -> list[dict]:
    day = today or date.today()
    if isinstance(day, datetime):
        day = day.date()
    rows = conn.execute(
        "SELECT l.*, d.name, d.model, d.location FROM loans l "
        "JOIN devices d ON d.asset_id = l.asset_id "
        "WHERE l.return_time IS NULL "
        "ORDER BY COALESCE(NULLIF(l.due_date, ''), '9999-12-31'), l.lend_time"
    ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["overdue"] = bool(item["due_date"] and item["due_date"] < day.isoformat())
        result.append(item)
    return result


def history(conn, asset_id) -> list[dict]:
    rows = conn.execute(
        "SELECT l.*, d.name, d.model FROM loans l "
        "JOIN devices d ON d.asset_id = l.asset_id "
        "WHERE l.asset_id = ? ORDER BY l.lend_time ASC, l.id ASC",
        (normalize_asset(asset_id),),
    ).fetchall()
    return [dict(r) for r in rows]


def search(conn, keyword: str) -> list[dict]:
    kw = (keyword or "").strip()
    if not kw:
        return []
    like = f"%{kw}%"
    rows = conn.execute(
        "SELECT l.*, d.name, d.model FROM loans l "
        "JOIN devices d ON d.asset_id = l.asset_id "
        "WHERE l.asset_id LIKE ? OR d.name LIKE ? OR d.model LIKE ? "
        "OR l.borrower LIKE ? OR l.purpose LIKE ? OR IFNULL(l.register_ref, '') LIKE ? "
        "ORDER BY l.lend_time DESC, l.id DESC",
        (like, like, like, like, like, like),
    ).fetchall()
    return [dict(r) for r in rows]


def recent(conn, limit: int = 8) -> list[dict]:
    rows = conn.execute(
        "SELECT l.*, d.name, d.model FROM loans l "
        "JOIN devices d ON d.asset_id = l.asset_id "
        "ORDER BY l.lend_time DESC, l.id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [dict(r) for r in rows]


def summary(conn, today=None) -> dict:
    day = today or date.today()
    if isinstance(day, datetime):
        day = day.date()

    def scalar(sql: str, params=()) -> int:
        return int(conn.execute(sql, params).fetchone()[0])

    loans = scalar("SELECT COUNT(*) FROM loans")
    out = scalar("SELECT COUNT(*) FROM loans WHERE return_time IS NULL")
    return {
        "devices": scalar("SELECT COUNT(*) FROM devices"),
        "loans": loans,
        "out": out,
        "returned": loans - out,
        "overdue": scalar(
            "SELECT COUNT(*) FROM loans WHERE return_time IS NULL "
            "AND due_date IS NOT NULL AND due_date < ?",
            (day.isoformat(),),
        ),
    }

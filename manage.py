"""命令行工具：初始化、借还、查询和复跑测试。

示例：
    python manage.py init
    python manage.py status --today 2026-12-18
    python manage.py lend --asset DK-04 --borrower 测试同学 --teacher 陈佑楷 --at "2026-12-18 17:30"
    python manage.py verify
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

from borrow import ai, db, seed, service


def _print_rows(rows: list[dict]) -> None:
    for row in rows:
        due = row.get("due_date") or "未约定"
        back = row.get("return_time") or "未点收"
        print(
            f"  {row['asset_id']} {row.get('name', '')} {row.get('model', '')} | "
            f"{row['borrower']} | 借出 {row['lend_time']} | 约定 {due} | 点收 {back}"
        )


def cmd_init(args) -> None:
    conn = db.connect()
    try:
        report = seed.seed(conn, reset=args.reset, deliver=not args.no_delivery)
    finally:
        conn.close()
    if report["skipped"]:
        print("数据库已有数据，未重复导入；需要重来请加 --reset。")
    else:
        print(f"导入设备 {report['devices']} 台，登记 {report['loans']} 笔。")
        print(f"交付借出 RB-04：{'已写入' if report['delivered'] else '未写入'}")
    print(f"当前在外 {report['open']} 台。")


def cmd_status(args) -> None:
    conn = db.connect()
    try:
        today = date.fromisoformat(args.today) if args.today else date.today()
        stats = service.summary(conn, today=today)
        print(
            f"设备 {stats['devices']} 台，登记 {stats['loans']} 笔，"
            f"在外 {stats['out']} 台，逾期 {stats['overdue']} 台（截至 {today}）。"
        )
        for row in service.list_out(conn, today=today):
            flag = "逾期" if row["overdue"] else "在外"
            print(
                f"  {row['asset_id']} {row['name']} {row['model']} | {row['borrower']} | "
                f"借出 {row['lend_time']} | 约定 {row['due_date'] or '未约定'} | {flag}"
            )
    finally:
        conn.close()


def cmd_lend(args) -> None:
    conn = db.connect()
    try:
        loan = service.lend(
            conn,
            asset_id=args.asset,
            borrower=args.borrower,
            purpose=args.purpose,
            due_date=args.due,
            teacher=args.teacher,
            at=args.at,
            source="cli",
        )
        print("已借出：")
        _print_rows([loan])
    except service.BorrowError as exc:
        print(f"未借出：{exc}")
        sys.exit(1)
    finally:
        conn.close()


def cmd_return(args) -> None:
    conn = db.connect()
    try:
        if args.loan_id:
            loan = service.return_loan(
                conn,
                loan_id=args.loan_id,
                asset_id=args.asset,
                teacher=args.teacher,
                at=args.at,
            )
        else:
            loan = service.return_by_asset(
                conn, asset_id=args.asset, teacher=args.teacher, at=args.at
            )
        print("已点收：")
        _print_rows([loan])
    except service.BorrowError as exc:
        print(f"未点收：{exc}")
        sys.exit(1)
    finally:
        conn.close()


def cmd_history(args) -> None:
    conn = db.connect()
    try:
        rows = service.history(conn, args.asset)
        if not rows:
            print(f"{args.asset} 没有登记。")
        _print_rows(rows)
    finally:
        conn.close()


def cmd_ai(args) -> None:
    conn = db.connect()
    try:
        base = date.fromisoformat(args.date)
        use_llm = (not args.offline) and ai.provider_status()["configured"]
        result = ai.extract(args.text, conn, base_date=base, use_llm=use_llm)
        print(f"整理方式：{'大模型' if result.provider == 'llm' else '离线替身'}")
        print(f"结果：{'成功' if result.ok else '失败'}")
        print(f"资产编号：{result.asset_id or '（未确定）'}")
        print(f"借用人：{result.borrower or '（未确定）'}")
        print(f"用途：{result.purpose or '（空）'}")
        print(f"约定归还日：{result.due_date or '（未约定）'}")
        if result.candidates:
            print(f"候选：{'、'.join(result.candidates)}")
        if result.error:
            print(f"说明：{result.error}")
        for note in result.notes:
            print(f"提示：{note}")
    finally:
        conn.close()


def cmd_export(args) -> None:
    """导出纯业务数据快照，供课程非公开收件处留存。"""
    conn = db.connect()
    try:
        devices = [dict(r) for r in conn.execute("SELECT * FROM devices ORDER BY asset_id")]
        loans = [dict(r) for r in conn.execute("SELECT * FROM loans ORDER BY id")]
    finally:
        conn.close()
    payload = {
        "导出时间": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "说明": "仅业务数据，不含密钥、代码与环境；全部为虚构教学数据。",
        "设备台账": devices,
        "借用登记": loans,
    }
    target = Path(args.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已导出 {len(devices)} 台设备、{len(loans)} 笔登记到 {target}")


def cmd_verify(_args) -> None:
    cmd = [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"]
    print("运行：", " ".join(cmd))
    raise SystemExit(subprocess.call(cmd))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="实训室设备借用与归还助手")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", help="从两份 CSV 初始化数据库")
    p.add_argument("--reset", action="store_true", help="清空现有账目后重新导入")
    p.add_argument("--no-delivery", action="store_true", help="不执行交付用的 RB-04 借出")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("status", help="查看在外与逾期")
    p.add_argument("--today", help="业务日期 YYYY-MM-DD，默认系统日期")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("lend", help="办理借出")
    p.add_argument("--asset", required=True, help="资产编号，如 DK-04")
    p.add_argument("--borrower", required=True, help="借用人化名")
    p.add_argument("--teacher", required=True, help="经手老师")
    p.add_argument("--purpose", default="", help="用途")
    p.add_argument("--due", default=None, help="约定归还日 YYYY-MM-DD，可省略")
    p.add_argument("--at", default=None, help="借出时间 YYYY-MM-DD HH:MM，默认当前时间")
    p.set_defaults(func=cmd_lend)

    p = sub.add_parser("return", help="办理点收")
    p.add_argument("--loan-id", type=int, help="借出记录编号")
    p.add_argument("--asset", required=True, help="实际点收的资产编号")
    p.add_argument("--teacher", required=True, help="点收老师")
    p.add_argument("--at", default=None, help="点收时间 YYYY-MM-DD HH:MM，默认当前时间")
    p.set_defaults(func=cmd_return)

    p = sub.add_parser("history", help="按设备查历史")
    p.add_argument("--asset", required=True, help="资产编号")
    p.set_defaults(func=cmd_history)

    p = sub.add_parser("ai", help="试一条自然语言整理")
    p.add_argument("--text", required=True, help="同学的原话")
    p.add_argument("--date", default="2026-12-18", help="业务日期 YYYY-MM-DD")
    p.add_argument("--offline", action="store_true", help="强制使用离线替身")
    p.set_defaults(func=cmd_ai)

    p = sub.add_parser("verify", help="运行自动测试")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("export", help="导出纯业务数据快照")
    p.add_argument("--output", default="data/交付数据快照.json", help="输出文件路径")
    p.set_defaults(func=cmd_export)
    return parser


if __name__ == "__main__":
    args = build_parser().parse_args()
    args.func(args)

"""从「值班资料」的两份 CSV 初始化本地账目。

导入是幂等的：库里已有设备时默认跳过，--reset 才会清空重来。
按交付要求，导入完再调用本软件把 RB-04 借出，借用人使用虚构代称。
"""
from __future__ import annotations

import csv
import sys
from datetime import datetime
from pathlib import Path

from . import db, service
from .config import (
    DATA_SOURCE_DIR,
    DELIVERY_ASSET,
    DELIVERY_AT,
    DELIVERY_BORROWER,
    DELIVERY_TEACHER,
)

DEVICE_FIELDS = ("资产编号", "设备名称", "型号或套件标识", "归位位置")
LOAN_FIELDS = (
    "登记页码行号",
    "资产编号",
    "借用人（化名）",
    "用途",
    "借出签认时间",
    "经手老师",
    "约定归还日",
    "点收签认时间",
    "点收老师",
)


class SeedError(Exception):
    pass


def _read_csv(path: Path) -> tuple[list[dict], list[str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        return list(reader), list(reader.fieldnames or [])


def _require_fields(fields: list[str], required: tuple[str, ...], path: Path) -> None:
    missing = [name for name in required if name not in fields]
    if missing:
        raise SeedError(f"{path.name} 缺少列：{'、'.join(missing)}")


def _counts(conn) -> dict:
    devices = conn.execute("SELECT COUNT(*) FROM devices").fetchone()[0]
    loans = conn.execute("SELECT COUNT(*) FROM loans").fetchone()[0]
    opened = conn.execute("SELECT COUNT(*) FROM loans WHERE return_time IS NULL").fetchone()[0]
    return {"devices": int(devices), "loans": int(loans), "open": int(opened)}


def seed(conn, source_dir=None, reset: bool = False, deliver: bool = True) -> dict:
    source = Path(source_dir) if source_dir else DATA_SOURCE_DIR
    device_path = source / "设备台账.csv"
    ledger_path = source / "借用登记簿.csv"
    if not device_path.exists() or not ledger_path.exists():
        raise SeedError(f"找不到资料文件：{device_path} 或 {ledger_path}")

    if not reset and conn.execute("SELECT COUNT(*) FROM devices").fetchone()[0] > 0:
        return {"skipped": True, "delivered": False, **_counts(conn)}

    device_rows, device_fields = _read_csv(device_path)
    loan_rows, loan_fields = _read_csv(ledger_path)
    _require_fields(device_fields, DEVICE_FIELDS, device_path)
    _require_fields(loan_fields, LOAN_FIELDS, ledger_path)

    devices: list[dict] = []
    known_assets: set[str] = set()
    for line_no, row in enumerate(device_rows, start=2):
        asset = service.normalize_asset(row["资产编号"])
        if not asset:
            raise SeedError(f"设备台账第 {line_no} 行缺少资产编号。")
        if asset in known_assets:
            raise SeedError(f"设备台账第 {line_no} 行资产编号 {asset} 重复。")
        name = (row["设备名称"] or "").strip()
        model = (row["型号或套件标识"] or "").strip()
        location = (row["归位位置"] or "").strip()
        if not (name and model and location):
            raise SeedError(f"设备台账第 {line_no} 行字段不完整。")
        known_assets.add(asset)
        devices.append(
            {"asset_id": asset, "name": name, "model": model, "location": location}
        )

    loans: list[dict] = []
    refs: set[str] = set()
    open_assets: set[str] = set()
    for line_no, row in enumerate(loan_rows, start=2):
        ref = (row["登记页码行号"] or "").strip()
        if not ref:
            raise SeedError(f"借用登记簿第 {line_no} 行缺少登记页码行号。")
        if ref in refs:
            raise SeedError(f"借用登记簿的登记页码行号 {ref} 重复。")
        refs.add(ref)

        asset = service.normalize_asset(row["资产编号"])
        if asset not in known_assets:
            raise SeedError(f"登记 {ref} 的资产编号 {asset} 不在设备台账中。")

        borrower = (row["借用人（化名）"] or "").strip()
        teacher = (row["经手老师"] or "").strip()
        if not borrower or not teacher:
            raise SeedError(f"登记 {ref} 缺少借用人或经手老师。")

        lend_at = service.parse_datetime(row["借出签认时间"], f"{ref} 借出签认时间")

        due_raw = (row["约定归还日"] or "").strip()
        due = service.parse_date(due_raw, f"{ref} 约定归还日") if due_raw else None
        if due and due < lend_at.date():
            raise SeedError(f"登记 {ref} 的约定归还日早于借出日期。")

        return_raw = (row["点收签认时间"] or "").strip()
        return_at: datetime | None = None
        return_teacher = (row["点收老师"] or "").strip()
        if return_raw:
            return_at = service.parse_datetime(return_raw, f"{ref} 点收签认时间")
            if return_at < lend_at:
                raise SeedError(f"登记 {ref} 的点收时间早于借出时间。")
            if not return_teacher:
                raise SeedError(f"登记 {ref} 已点收但缺少点收老师。")
        else:
            return_teacher = ""
            if asset in open_assets:
                raise SeedError(f"{asset} 在登记簿里同时存在两笔未点收记录。")
            open_assets.add(asset)

        loans.append(
            {
                "register_ref": ref,
                "asset_id": asset,
                "borrower": borrower,
                "purpose": (row["用途"] or "").strip(),
                "lend_time": lend_at.strftime("%Y-%m-%d %H:%M"),
                "lend_teacher": teacher,
                "due_date": due.isoformat() if due else None,
                "return_time": return_at.strftime("%Y-%m-%d %H:%M") if return_at else None,
                "return_teacher": return_teacher or None,
            }
        )

    with conn:
        conn.execute("DELETE FROM loans")
        conn.execute("DELETE FROM devices")
        conn.executemany(
            "INSERT INTO devices (asset_id, name, model, location) VALUES (?, ?, ?, ?)",
            [(d["asset_id"], d["name"], d["model"], d["location"]) for d in devices],
        )
        conn.executemany(
            "INSERT INTO loans (register_ref, asset_id, borrower, purpose, lend_time, "
            "lend_teacher, due_date, return_time, return_teacher, source) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'seed')",
            [
                (
                    l["register_ref"],
                    l["asset_id"],
                    l["borrower"],
                    l["purpose"],
                    l["lend_time"],
                    l["lend_teacher"],
                    l["due_date"],
                    l["return_time"],
                    l["return_teacher"],
                )
                for l in loans
            ],
        )

    delivered = False
    if deliver and service.active_loan(conn, DELIVERY_ASSET) is None:
        try:
            service.lend(
                conn,
                asset_id=DELIVERY_ASSET,
                borrower=DELIVERY_BORROWER,
                teacher=DELIVERY_TEACHER,
                at=DELIVERY_AT,
                source="delivery",
            )
            delivered = True
        except service.DeviceNotFound:
            # 换成其他资料时可能没有 RB-04，导入本身仍然有效。
            delivered = False

    return {"skipped": False, "delivered": delivered, **_counts(conn)}


if __name__ == "__main__":
    connection = db.connect()
    try:
        report = seed(connection, reset="--reset" in sys.argv)
    finally:
        connection.close()
    if report["skipped"]:
        print("数据库已有数据，未重复导入；需要重来请加 --reset。")
    else:
        print(f"导入设备 {report['devices']} 台，登记 {report['loans']} 笔。")
        print(f"按交付要求借出 {DELIVERY_ASSET}：{'已写入' if report['delivered'] else '未写入'}")
    print(f"当前在外 {report['open']} 台。")

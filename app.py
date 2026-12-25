"""实训室设备借用与归还助手 · Streamlit 界面。

启动：streamlit run app.py
"""
from __future__ import annotations

from datetime import date, datetime, time

import streamlit as st

from borrow import ai, db, seed, service
from borrow.config import HANDOVER_AT, db_path

st.set_page_config(page_title="实训室设备借用与归还助手", layout="wide")


def flash(message: str, kind: str = "success") -> None:
    st.session_state["_flash"] = (kind, message)


def show_flash() -> None:
    item = st.session_state.pop("_flash", None)
    if item:
        getattr(st, item[0])(item[1])


def device_labels(devices: list[dict]) -> dict[str, str]:
    return {
        d["asset_id"]: f"{d['asset_id']} · {d['name']} · {d['model']} · {d['location']}"
        for d in devices
    }


def status_text(row: dict, biz_date: date) -> str:
    if row["return_time"]:
        return "已归还"
    if row["due_date"] and row["due_date"] < biz_date.isoformat():
        return "在外 · 逾期"
    return "在外"


def page_overview(conn, biz_date: date) -> None:
    st.subheader("交接概览")
    stats = service.summary(conn, today=biz_date)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("在册设备", stats["devices"])
    c2.metric("当前在外", stats["out"])
    c3.metric("其中逾期", stats["overdue"])
    c4.metric("登记总数", stats["loans"])

    st.markdown("**当前在外设备**（以点收为准，未点收一律算在外）")
    out_rows = service.list_out(conn, today=biz_date)
    if out_rows:
        st.dataframe(
            [
                {
                    "资产编号": r["asset_id"],
                    "设备": r["name"],
                    "型号": r["model"],
                    "借用人": r["borrower"],
                    "用途": r["purpose"] or "—",
                    "借出时间": r["lend_time"],
                    "约定归还": r["due_date"] or "未约定",
                    "状态": "逾期" if r["overdue"] else "在外",
                }
                for r in out_rows
            ],
            width="stretch",
            hide_index=True,
        )
    else:
        st.info("当前没有在外设备。")
    st.caption("约定归还日到了、同学在群里说已还，都不能代替点收；未点收的设备不能再次借出。")

    st.markdown("**最近登记**")
    st.dataframe(
        [
            {
                "登记": r["register_ref"] or "（本机）",
                "资产编号": r["asset_id"],
                "借用人": r["borrower"],
                "借出": r["lend_time"],
                "点收": r["return_time"] or "未点收",
                "状态": status_text(r, biz_date),
            }
            for r in service.recent(conn, 8)
        ],
        width="stretch",
        hide_index=True,
    )


def render_ai_result(result: ai.Extraction) -> None:
    st.subheader("2. 核对整理结果")
    label = "大模型" if result.provider == "llm" else "离线替身"
    if result.ok:
        st.success(f"整理完成（{label}）。字段可以修改，确认无误后再提交借出。")
    else:
        st.error(result.error or "整理失败，未生成借出信息。")
    for note in result.notes:
        st.warning(note)
    if result.candidates:
        st.write("候选资产编号：" + "、".join(result.candidates))
    st.dataframe(
        [
            {"字段": "资产编号", "整理结果": result.asset_id or "（未确定）"},
            {"字段": "借用人", "整理结果": result.borrower or "（未确定）"},
            {"字段": "用途", "整理结果": result.purpose or "（空）"},
            {"字段": "约定归还日", "整理结果": result.due_date or "（未约定）"},
        ],
        width="stretch",
        hide_index=True,
    )
    if result.raw:
        with st.expander("查看原话"):
            st.text(result.raw)
    st.caption("整理结果只做预填，不会自动记账；整理失败不会生成任何借出记录。")


def page_lend(conn, biz_date: date) -> None:
    st.subheader("智能整理并办理借出")
    info = ai.provider_status()
    if info["configured"]:
        st.success(f"已配置课程大模型（{info['model']}）。整理结果需要人工核对后才会写入账目。")
    else:
        st.info(
            "未检测到课程大模型凭据，当前使用离线替身（规则解析）演示整理流程；"
            "真实调用尚未验证。把课程配置填入 .env 后即可改用大模型。"
        )

    with st.form("ai_form"):
        text = st.text_area(
            "同学的原话",
            height=120,
            placeholder="例如：周乐恒：定时采样用的 ESP32 想借 DK-01，下周一还。",
            key="ai_text",
        )
        col1, col2 = st.columns(2)
        llm_clicked = col1.form_submit_button(
            "用大模型整理", type="primary", disabled=not info["configured"]
        )
        offline_clicked = col2.form_submit_button("用离线替身整理")
    if llm_clicked or offline_clicked:
        st.session_state["ai_result"] = ai.extract(
            text, conn, base_date=biz_date, use_llm=bool(llm_clicked)
        )

    result = st.session_state.get("ai_result")
    if result:
        render_ai_result(result)

    devices = service.list_devices(conn)
    labels = device_labels(devices)
    options = list(labels)
    default_asset = result.asset_id if result and result.asset_id in options else None

    st.subheader("3. 核对并办理借出")
    with st.form("lend_form"):
        asset = st.selectbox(
            "资产编号（以实物贴纸为准）",
            options,
            index=options.index(default_asset) if default_asset else None,
            format_func=lambda x: labels[x],
            placeholder="请选择资产编号",
        )
        borrower = st.text_input(
            "借用人（虚构化名）", value=(result.borrower or "") if result else ""
        )
        purpose = st.text_input("用途", value=result.purpose if result else "")
        due_default = None
        if result and result.due_date:
            try:
                due_default = date.fromisoformat(result.due_date)
            except ValueError:
                due_default = None
        due = st.date_input("约定归还日（可留空）", value=due_default)
        teacher = st.text_input("经手老师", value="陈佑楷")
        c1, c2 = st.columns(2)
        lend_date = c1.date_input("借出日期", value=biz_date)
        lend_time = c2.time_input("借出时刻", value=time(17, 0))
        submitted = st.form_submit_button("提交借出", type="primary")

    if submitted:
        if not asset:
            st.error("请选择资产编号。")
            return
        try:
            loan = service.lend(
                conn,
                asset_id=asset,
                borrower=borrower,
                purpose=purpose,
                due_date=due,
                teacher=teacher,
                at=datetime.combine(lend_date, lend_time),
                source="ai" if result else "ui",
                source_text=result.raw if result else None,
            )
        except service.BorrowError as exc:
            st.error(str(exc))
        else:
            st.session_state.pop("ai_result", None)
            flash(
                f"已借出 {loan['asset_id']} 给 {loan['borrower']}，"
                f"借出时间 {loan['lend_time']}。"
            )
            st.rerun()


def page_return(conn, biz_date: date) -> None:
    st.subheader("办理归还")
    st.warning("群聊、便笺或同学口头的“已还 / 放回了”都不能代替点收；编号对不上时不写入归还。")

    out_rows = service.list_out(conn, today=biz_date)
    if not out_rows:
        st.info("当前没有待归还的设备。")
        return

    by_id = {row["id"]: row for row in out_rows}
    loan_ids = list(by_id)

    def loan_label(loan_id: int) -> str:
        row = by_id[loan_id]
        due = row["due_date"] or "未约定"
        flag = " · 逾期" if row["overdue"] else ""
        return (
            f"{row['asset_id']} · {row['borrower']} · 借出 {row['lend_time']}"
            f" · 约定 {due}{flag}"
        )

    loan_id = st.selectbox("选择待归还记录", loan_ids, format_func=loan_label)
    current = by_id[loan_id]
    st.dataframe(
        [
            {"字段": "资产编号", "内容": current["asset_id"]},
            {"字段": "设备", "内容": f"{current['name']} · {current['model']}"},
            {"字段": "借用人", "内容": current["borrower"]},
            {"字段": "借出时间", "内容": current["lend_time"]},
            {"字段": "经手老师", "内容": current["lend_teacher"]},
            {"字段": "约定归还", "内容": current["due_date"] or "未约定"},
        ],
        width="stretch",
        hide_index=True,
    )

    devices = service.list_devices(conn)
    labels = device_labels(devices)
    options = list(labels)

    with st.form("return_form"):
        actual = st.selectbox(
            "实际点收的资产编号（翻看实物贴纸）",
            options,
            index=options.index(current["asset_id"])
            if current["asset_id"] in options
            else 0,
            format_func=lambda x: labels[x],
        )
        teacher = st.text_input("点收老师", value="陈佑楷")
        c1, c2 = st.columns(2)
        return_date = c1.date_input("点收日期", value=biz_date)
        return_time = c2.time_input("点收时刻", value=time(17, 0))
        submitted = st.form_submit_button("确认点收", type="primary")

    if submitted:
        try:
            loan = service.return_loan(
                conn,
                loan_id=loan_id,
                asset_id=actual,
                teacher=teacher,
                at=datetime.combine(return_date, return_time),
            )
        except service.ReturnMismatch as exc:
            st.error(str(exc))
        except service.BorrowError as exc:
            st.error(str(exc))
        else:
            flash(
                f"已点收 {loan['asset_id']}，归还时间 {loan['return_time']}，"
                "该设备现在可以再次借出。"
            )
            st.rerun()


def page_history(conn, biz_date: date) -> None:
    st.subheader("历史查询")
    mode = st.radio(
        "查询方式", ["按设备查历史", "关键字搜索"], horizontal=True
    )

    if mode == "按设备查历史":
        devices = service.list_devices(conn)
        labels = device_labels(devices)
        asset = st.selectbox(
            "资产编号",
            list(labels),
            format_func=lambda x: labels[x],
        )
        rows = service.history(conn, asset)
        st.dataframe(
            [
                {
                    "登记": r["register_ref"] or "（本机）",
                    "借用人": r["borrower"],
                    "用途": r["purpose"] or "—",
                    "借出": r["lend_time"],
                    "经手老师": r["lend_teacher"],
                    "约定归还": r["due_date"] or "未约定",
                    "实际归还": r["return_time"] or "未点收",
                    "点收老师": r["return_teacher"] or "—",
                    "状态": status_text(r, biz_date),
                }
                for r in rows
            ],
            width="stretch",
            hide_index=True,
        )
        st.caption("归还后设备可以再次借出，旧记录继续保留、可查。")
    else:
        keyword = st.text_input(
            "关键字",
            placeholder="资产编号、设备名称、型号、借用人、用途或页码行号，例如 MT-01",
        )
        if keyword.strip():
            rows = service.search(conn, keyword)
            if rows:
                st.dataframe(
                    [
                        {
                            "登记": r["register_ref"] or "（本机）",
                            "资产编号": r["asset_id"],
                            "设备": f"{r['name']} · {r['model']}",
                            "借用人": r["borrower"],
                            "借出": r["lend_time"],
                            "实际归还": r["return_time"] or "未点收",
                            "状态": status_text(r, biz_date),
                        }
                        for r in rows
                    ],
                    width="stretch",
                    hide_index=True,
                )
            else:
                st.info("没有匹配的记录。")


def page_data(conn) -> None:
    st.subheader("数据与验证")
    stats = service.summary(conn)
    c1, c2, c3 = st.columns(3)
    c1.metric("设备", stats["devices"])
    c2.metric("登记", stats["loans"])
    c3.metric("当前在外", stats["out"])

    st.caption(f"运行时数据库：{db_path()}（已在 .gitignore 中排除，不进 Git）")
    st.code(
        "python -m pip install -r requirements.txt\n"
        "python manage.py init\n"
        "streamlit run app.py\n"
        "python -m unittest discover -s tests -v",
        language="powershell",
    )

    st.markdown("**重新导入资料**")
    st.caption("会清空本机账目，再导入两份 CSV，并按交付要求借出 RB-04。")
    confirmed = st.checkbox("我确认清空本机账目并重新导入")
    if st.button("重置并重新导入", disabled=not confirmed):
        report = seed.seed(conn, reset=True, deliver=True)
        flash(
            f"已导入 {report['devices']} 台设备、{report['loans']} 笔登记；"
            f"当前在外 {report['open']} 台。"
        )
        st.rerun()

    st.markdown("**两处容易做错的业务漏洞**")
    st.markdown(
        "1. **按型号借设备**：ESP32 有 DK-01 至 DK-08 八块、万用表四块。"
        "型号相同但实物不同，必须用资产编号；AI 只给出候选，不会按型号直接记账。\n"
        "2. **把“说已还”当成已还**：陈俊熙说 MT-01 放在门边，实际点收的是 MT-03。"
        "归还必须核对实物编号，编号不一致时系统拒绝写入，MT-01 仍算在外、不能再次借出。"
    )
    st.caption("另有：周乐恒把 DK-07 更正为 DK-01、群里同一条消息发了两遍；归期可以空白；逾期不等于已还。")


def main() -> None:
    conn = db.connect()
    try:
        if service.summary(conn)["devices"] == 0:
            seed.seed(conn, deliver=True)

        st.sidebar.title("值班台")
        biz_date = st.sidebar.date_input(
            "当前业务日期",
            value=date(2026, 12, 18),
            help="接班时点为 2026-12-18 17:00；逾期判断与相对日期都以它为准。",
        )
        page = st.sidebar.radio(
            "功能", ["交接概览", "智能借出", "办理归还", "历史查询", "数据与验证"]
        )
        st.sidebar.divider()
        info = ai.provider_status()
        if info["configured"]:
            st.sidebar.caption(f"AI：大模型（{info['model']}）")
        else:
            st.sidebar.caption("AI：离线替身（未配置课程凭据）")
        st.sidebar.caption(f"数据库：{db_path()}")

        st.title("实训室设备借用与归还助手")
        st.caption(f"接班时点 {HANDOVER_AT} · 按单件办理 · 虚构教学数据")
        show_flash()

        if page == "交接概览":
            page_overview(conn, biz_date)
        elif page == "智能借出":
            page_lend(conn, biz_date)
        elif page == "办理归还":
            page_return(conn, biz_date)
        elif page == "历史查询":
            page_history(conn, biz_date)
        else:
            page_data(conn)
    finally:
        conn.close()


main()

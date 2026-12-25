# 实训室设备借用与归还助手

《AI 大模型应用与工程实践》个人工程考核 · V1.1R 信通实训室版。

按单件办理借还：确认设备和借用人后，老师实际交付或点收才写账；未点收的设备不能再次借出；归还可以留空；归还后旧记录继续可查。数据全部为虚构教学数据。

## 1. 业务规则怎样落地

- **资产编号认实物**。台账里 ESP32 有 DK-01 至 DK-08 八块、万用表四块，型号相同也不能互相代替。
- **点收才算归还**。借用登记簿中“点收签认时间”为空即仍在外面；群聊、便签、口头声明都不单独改账。
- **归还核对编号**。点收时输入实际拿到的资产编号，与借出编号不一致就拒绝写入。
- **归期可以未知**。约定归还日留空表示没有约定；到期不等于已还，逾期仍然算在外。
- **历史保留**。归还后设备可再借，旧记录按借出时间保留，可按设备或关键字查询。
- 接班时点为 **2026-12-18 17:00**，界面默认业务日期也取这一天，可手动调整。

## 2. 快速开始

环境：Python 3.12。

```powershell
cd student
python -m pip install -r requirements.txt
Copy-Item .env.example .env    # 已有 .env 时跳过
python manage.py init          # 导入两份 CSV，并按交付要求借出 RB-04
streamlit run app.py
```

浏览器打开 `http://localhost:8501`。

`manage.py init` 做两件事：

1. 从 `值班资料/设备台账.csv`、`值班资料/借用登记簿.csv` 导入 36 台设备、72 笔登记；
2. 调用本软件把 **RB-04** 借给虚构代称 **林嘉禾**（经手老师 陈佑楷，借出时间 2026-12-18 17:20），保持在外。

运行数据库在 `data/borrow.db`，已被 `.gitignore` 排除；克隆仓库后执行一次 `init` 即可复原交接状态。

### 用副本试用

```powershell
Copy-Item data\borrow.db data\trial.db
$env:BORROW_DB="data/trial.db"
streamlit run app.py
```

`BORROW_DB` 指向哪个文件，界面和命令行就操作哪个库；练习记录不会混进交付数据。

### 课程大模型配置

把课程提供的地址（到接口根路径，不含 `/chat/completions`）、密钥和模型名填入本机 `.env`：

```
COURSE_BASE_URL=https://...
COURSE_API_KEY=...
COURSE_MODEL=...
```

没有凭据时，界面会明确显示“离线替身（未配置课程凭据）”，用规则解析演示同一套整理流程。**.env 不进 Git。**

## 3. 功能

| 页面 | 作用 |
|---|---|
| 交接概览 | 在册/在外/逾期/登记总数；在外清单与最近登记 |
| 智能借出 | 输入同学原话 → AI 整理 → 人工核对修改 → 提交借出 |
| 办理归还 | 选择在外记录 → 输入实际点收编号 → 点收；编号不符拒绝 |
| 历史查询 | 按设备查每次借出、约定归还、实际归还；或按关键字搜索 |
| 数据与验证 | 数据库位置、重新导入、复跑命令与易错点说明 |

命令行也可复跑关键业务：

```powershell
python manage.py status --today 2026-12-18
python manage.py history --asset MT-01
python manage.py ai --text "周乐恒：ESPN 想借 DK-07，下周一还。打错了，DK-01。"
python manage.py export        # 导出纯业务数据快照到 data/交付数据快照.json
python manage.py verify        # 运行自动测试
```

## 4. AI 整理模块

- 调用 `/chat/completions`，要求模型只输出 JSON（`asset_id / borrower / purpose / due_date`），并把台账清单放进提示词。
- 返回值 **必须回台账校验**：编号不在台账、没有借用人、只给型号，都判为整理失败。
- 只提到型号时列出全部候选（例如 8 台 ESP32），要求按实物贴纸上的编号选择，不按型号直接记账。
- 原话出现多个编号时，按最后提到的预填，并提示“请核对是否属于自我更正”。
- 整理结果只写入表单，**点“提交借出”才写数据库**；整理失败不产生任何记录。
- 调用异常（网络、非 JSON、字段缺失）按失败展示，可改用“离线替身”重新整理，但不会把失败显示成成功。

## 5. 两处容易做错的业务漏洞及防护

这两处是通读资料后发现的真实数据陷阱，均由测试固定：

### 漏洞一：按型号/名称借设备，会借错实物

台账中 ESP32 开发板有 8 块（DK-01 至 DK-08），万用表 4 块，人形机器人、传感器也有多块同型号。同学说“借上次那块 ESP32”时，只按型号匹配无法确定是哪一块。

**防护**：所有借出/归还都只认资产编号；AI 只给候选，编号缺失或不在台账时整理判为失败，界面要求人工选择编号。

核对：`tests/test_ai.py::test_offline_model_name_gives_candidates_not_success`、`tests/test_service.py::test_unknown_asset_is_rejected`。

### 漏洞二：把“同学说已还”当成已还，或点收了另一台

登记簿 06-03 的 MT-01 仍未点收；06-10 的 MT-03 已在 12-18 15:04 点收。群聊里陈俊熙说“MT-01 放在门边了”，但交班便笺写明门口那台翻过来是 MT-03，陈老师也回复“刚点过的是尾号 03”。

**防护**：归还必须输入实际点收编号；与借出编号不一致时拒绝写入并保持原记录在外。群聊/便笺不触发任何自动改账。未点收的 MT-01 不能再次借出。

核对：`tests/test_service.py::test_return_with_wrong_asset_is_rejected`、`tests/test_app.py::test_wrong_asset_return_is_rejected_in_ui`、`tests/test_service.py::test_overdue_is_not_returned`。

另有几处同源易错点，也已覆盖：

- 周乐恒先在群里说 DK-07，随后更正为 DK-01（贴纸尾号 01）；
- 群聊同一条归还消息重复发送；
- US-04、TH-04 没有约定归还日，属正常状态；
- MT-01 约定 12-17，逾期仍未归还，不等于已还。

## 6. 验证材料

### 自动测试

```powershell
python -m unittest discover -s tests -v
```

预期结果（本机实测）：

```
Ran 33 tests in 4.7s
OK
```

测试分三层：

- `tests/test_service.py`：导入行数、在外集合、借出拦截、错台归还、逾期、历史顺序、重复归还；
- `tests/test_ai.py`：自我更正、型号候选、无法解析、归还语句、大模型幻觉编号、调用失败；
- `tests/test_app.py`：用 Streamlit `AppTest` 驱动真实页面，验证指标数字、AI 预填、错台归还、正确点收、提交才写库。

### 手工核对（交付状态）

```powershell
python manage.py init --reset
python manage.py status --today 2026-12-18
```

预期：设备 36 台，登记 73 笔（72 笔原始登记 + 1 笔交付借出），在外 8 台，逾期 1 台（MT-01）；在外清单包含 RB-04 / 林嘉禾 / 2026-12-18 17:20。

再核对：

```powershell
python manage.py history --asset MT-01
```

预期 3 条历史，最后一条 `06-03` 无点收时间，仍在外。

界面手工验证：

1. 首页指标为 36 / 8 / 1 / 73；
2. 智能借出粘贴“周乐恒：……DK-07……打错了，DK-01……”，离线整理后预填 DK-01、周乐恒、下周一（2026-12-21），并提示多编号；
3. 办理归还选 MT-01，点收编号改成 MT-03 提交，出现“编号不一致…未写入归还”，MT-01 仍在外；
4. 历史查询 MT-01 能看到 3 条记录，最早为登记 02-01。

### 数据快照

```powershell
python manage.py export
```

生成 `data/交付数据快照.json`，只含设备台账与借用登记（业务数据），不含密钥、代码和环境，可另存到课程指定的非公开收件处。

## 7. 目录结构

```
student/
├── app.py                 # Streamlit 界面
├── manage.py              # 初始化、借还、查询、导出、测试
├── borrow/
│   ├── config.py          # 路径、接班时点、交付借出参数
│   ├── db.py              # SQLite 表结构
│   ├── seed.py            # 两份 CSV 的校验与导入
│   ├── service.py         # 借出/归还/查询规则
│   └── ai.py              # 大模型整理 + 离线替身 + 台账校验
├── tests/                 # 业务、AI、界面三层测试
├── 值班资料/              # 课程提供的虚构资料（CSV/PDF/文本）
├── requirements.txt
└── .env.example
```

## 8. 开发中的工程取舍

以下记录均可由代码、测试或提交历史复核。聊天原话/截图按课程要求由本人另行留存。

1. **AI 结果只预填，不自动记账。**
   当时决定：整理成功后是否直接写借出记录。处理：整理只填表单，人工核对编号与借用人后点“提交借出”才写库；理由是有误必须能改、整理失败不能算成功。核对：`app.py` 的 `page_lend`，`tests/test_ai.py`，`tests/test_app.py::test_lend_from_ui_writes_only_on_submit`。

2. **只报型号时不猜编号。**
   当时决定：模型只返回“ESP32”时按型号借出还是要求编号。处理：列出台账中全部同型号候选，整理判为失败，必须按贴纸编号选择；理由是型号重复，按名称借会借错实物。核对：`tests/test_ai.py::test_offline_model_name_gives_candidates_not_success`，`python manage.py ai --text "林嘉禾：想借一台 ESP32"`。

3. **验证中发现表单取值问题后改为表单提交。**
   当时决定：输入框与整理按钮是否放在同一表单。处理：浏览器复验时出现“文字已填但提交读到空值”，把输入框与两个整理按钮放入 `st.form`，提交时一起读取，再用 AppTest 与浏览器各复验一次；理由是减少输入与提交之间的状态丢失。核对：`app.py` 的 `ai_form`、`tests/test_app.py::test_ai_prefill_with_self_correction`、对应提交差异。

课程的中段检查与需求变更尚未进行；变更发布后会在同一仓库继续提交并保留初版历史。

## 9. 尚未验证

- 真实课程大模型调用：本机没有 `.env` 凭据，只验证了离线替身、JSON 解析与失败处理；配置真实凭据后需按“智能借出”页再跑一次，确认模型输出能被台账校验并通过。
- 40 分钟中段检查中的纸笔环节（独立判断与验证设计）。
- 课程第 5–7 天发布的变更需求及回归。
- 大模型对相对日期（如“下周二”）的换算效果，目前只在离线替身中按业务日期验证；真实模型需实际调用确认。

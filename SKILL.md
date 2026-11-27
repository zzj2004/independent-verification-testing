---
name: independent-verification-testing
description: |
  在代码变更后执行独立验证测试（IVT）：分离测试设计、执行、审计、红队与裁决角色，冻结测试和源码基线，采集可复核证据，并依据风险、断言、覆盖率、变异测试和自我欺瞒信号实施质量门禁。
  适用于编码完成、提交 PR、合并或发布前、缺陷修复回归，以及需要独立测试策略、对抗验证或证据包的场景。
  触发词：独立验证测试、IVT、证据驱动测试、测试门禁、断言审计、变异测试、对抗验证。
---

# Independent Verification Testing

> 不让编码 Agent 既当运动员又当裁判；没有证据的结论一律视为未验证。

## 不可突破的边界

- 只读产品代码、需求和契约；不得修改产品代码、删除既有测试、弱化断言或降低阈值来换取通过。
- 不采信“已自测/已通过”等自然语言自评，只读取需求、diff、契约、历史缺陷和原始工具结果。
- 测试设计、审计、红队和裁决应使用相互独立的 Agent/上下文。无法做到时，必须标记为“非独立辅助验证”并升级人工复核，禁止假装角色隔离已经实现。
- 本 Skill 不创建沙箱，也不自带覆盖率或变异测试引擎；执行前必须由外部环境提供干净沙箱和相应工具。哈希用于篡改检测，不等于访问控制或不可变存储。
- 运行脚本需要 Python 3.10+；规范化指标产物必须与原始工具报告绑定，但适配器与独立身份的真实性仍由 CI/部署环境保证。

## 工作流

### 1. 建立运行与冻结基线

确定 `light`（低/中风险）或 `full`（高风险/发布前）模式。高风险禁止 light。收集事实输入，并在任何测试改动前执行：

```bash
python scripts/ivt_evidence.py init --project-root <仓库> --run-dir <新证据目录> --mode full --risk-level high --source-path <产品代码路径> --input-path <需求或契约路径> --revision <提交ID> --metric-baseline <上一轮gate-report.json>
python scripts/ivt_evidence.py freeze --run-dir <证据目录> --path <测试文件或目录> --path <其他基线>
```

`init` 固化源码、需求/契约、阈值和历史指标基线。首次运行没有历史指标时须人工复核。按 `references/workflow.md` 建立“需求—变更—风险—用例—证据”追溯，缺失输入不得编造。

### 2. 独立设计、执行与对抗验证

测试设计角色独立选择测试层次。每个用例设计精确结果、状态、负向和副作用断言，并说明如何证明测试能抓住缺陷。在确认的干净沙箱中运行真实项目命令：

```bash
python scripts/ivt_evidence.py run --run-dir <证据目录> --evidence-id RUN-001 --test-id CASE-001 --requirement-id REQ-001 --risk-id RISK-001 --sandbox-confirmed --timeout 1800 --command <测试命令及其参数>
python scripts/ivt_evidence.py register --run-dir <证据目录> --evidence-id RUN-001 --kind coverage --path <原始报告>
python scripts/ivt_evidence.py register --run-dir <证据目录> --evidence-id RUN-001 --kind coverage --path <规范化coverage产物>
```

审计、覆盖率、变异和 flaky 数字必须同时引用运行证据和已登记的规范化产物；规范化覆盖率/变异产物还须引用原始报告产物。按 `references/audit-checklists.md` 独立审计；完整模式 flaky 至少两次不同运行。脚本只执行和存证，不替代语义审计。

### 3. 封存与门禁裁决

执行基线对比，由审计角色基于真实结果填写证据目录内的 `assessment.json`，再封存并裁决：

```bash
python scripts/ivt_evidence.py baseline --run-dir <证据目录>
python scripts/ivt_evidence.py seal --run-dir <证据目录>
python scripts/ivt_gate.py --run-dir <证据目录>
```

执行前后及裁决时都会校验源码/需求快照，并对账全部运行；被排除的失败重跑必须有缺陷/信号闭环或人工复核。审计升级为高风险时强制 full。门禁输出 `PASS`、`CONDITIONAL_PASS`、`BLOCK` 或 `HUMAN_REVIEW`，以及逐指标证据、阈值、基线、评分、排除运行、残余风险和修复建议。封存后不得改写证据；修复后创建新运行目录重新独立验证。详细规则见 `references/quality-gates.md` 和 `references/evidence-contract.md`。

## 输入与输出

输入：需求/验收标准、代码 diff、契约与数据模型、历史缺陷、环境信息、现有测试与质量基线、项目阈值。

输出：风险矩阵、独立策略与用例、执行证据包、覆盖/变异/flaky 结果、缺陷与复现步骤、审计清单、未覆盖风险声明、机器可读门禁报告和编码 Agent 修复反馈。

## 资源导航

| 资源 | 用途 |
|---|---|
| `README.md` | 安装、验证、快速使用与跨平台 Agent 集成说明 |
| `references/roles-and-permissions.md` | 六角色职责、权限矩阵、隔离与人工升级 |
| `references/workflow.md` | 七阶段 SOP 与轻量/完整模式 |
| `references/evidence-contract.md` | 证据目录、命令、规范化产物和完整性契约 |
| `references/quality-gates.md` | 指标公式、历史基线、阈值检测、评分及裁决 |
| `references/audit-checklists.md` | 需求、断言、覆盖、mock、flaky、自我欺瞒与红队检查 |
| `assets/` | 风险、策略、用例、缺陷、评估、规范化指标和门禁模板 |
| `scripts/ivt_evidence.py` | 快照绑定、基线、执行、产物、封存与校验 |
| `scripts/ivt_gate.py` | 产物内容核对、指标计算与门禁报告 |
| `scripts/test_ivt.py` | 真实 unittest 与对抗分支测试；数据均为 TEST DATA ONLY |

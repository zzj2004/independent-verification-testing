# 证据规范与机器契约

## 证据目录

`init` 创建新目录，不覆盖已有目录：

```text
run-config.json                 # 运行 ID、模式、风险、项目根、revision、创建时间
source-baseline.json            # 产品源码与需求/契约的文件哈希和聚合摘要
baseline.json                   # freeze 生成的测试文件 SHA-256 基线
threshold-baseline.json         # 历史/默认阈值快照
quality-thresholds.json         # 本次阈值；自动与历史快照比较
metric-baseline.json            # 上一轮 gate-report 中的强断言/覆盖/变异基线
runs/RUN-*.json                 # 命令、追溯 ID、环境、退出码、源码一致性、日志哈希
runs/RUN-*.log                  # 原始合并日志
artifacts/<RUN-ID>/             # 原始工具报告与规范化指标产物
reports/baseline-changes.json
assessment.template.json        # 不会被当作完成评估
assessment.json                 # 独立审计后创建并纳入 manifest
*-artifact.template.json        # audit/coverage/mutation/flaky 规范化模板
manifest.json                   # seal 生成的文件清单
gate-report.json/.md            # 门禁输出，不属于封存清单
```

JSON 均使用 UTF-8 和原子替换。`run` 返回 `recorded` 仅表示已记录，不代表测试通过；必须查看 `test_status`、`source_consistent` 和最终门禁。

## 初始化与版本绑定

```bash
python scripts/ivt_evidence.py init \
  --project-root REPO --run-dir RUN --mode full --risk-level high \
  --source-path src --source-path schemas \
  --input-path requirements.md --input-path contracts \
  --revision COMMIT_SHA \
  --metric-baseline previous-run/gate-report.json \
  --threshold-baseline previous-run/quality-thresholds.json
```

- `--source-path`、`--input-path` 至少各一项，使用相对项目根目录的路径；应覆盖本次全部相关产品代码和事实输入。
- 聚合摘要同时绑定路径、大小和 SHA-256。`.git`、`__pycache__`、常见测试缓存和 `.pyc` 不纳入源码快照，其他源码变化均视为漂移。
- 执行前漂移会拒绝运行；执行后漂移将运行标为失败；封存前和裁决时再次校验。
- `--revision` 记录提交标识，但内容哈希才是脚本实际验证依据。首次无历史指标基线时必须人工复核，不得伪造上一轮结果。
- 历史门禁报告必须来自上一轮 `PASS`，其 manifest 哈希与完整性必须一致；历史阈值也必须被上一轮 manifest 覆盖。不可信输入只触发人工复核，不能用于放行。
- 内置阈值是不可降低的安全下限；历史阈值只能提高要求，不能直接覆盖为更宽松值。

## 命令契约

```bash
# 冻结一个或多个测试文件/目录；单次快照最多 50000 个文件
python scripts/ivt_evidence.py freeze --run-dir RUN --path tests --path contracts

# 运行；--command 后保持原参数，shell=False，POSIX 使用独立进程组
python scripts/ivt_evidence.py run --run-dir RUN --evidence-id RUN-001 \
  --test-id CASE-001 --requirement-id REQ-001 --risk-id RISK-001 \
  --actor execution-agent --sandbox-confirmed --expect-exit 0 --timeout 1800 \
  --command python -m unittest discover -s tests -v

# 原始报告与规范化产物都登记；单文件上限 100 MiB
python scripts/ivt_evidence.py register --run-dir RUN --evidence-id RUN-001 --kind coverage --path raw-coverage.json
python scripts/ivt_evidence.py register --run-dir RUN --evidence-id RUN-001 --kind coverage --path normalized-coverage.json

# 对比测试基线、确认源码未漂移并封存、验证
python scripts/ivt_evidence.py baseline --run-dir RUN
python scripts/ivt_evidence.py seal --run-dir RUN --actor audit-agent
python scripts/ivt_evidence.py verify --run-dir RUN

# 只接受 RUN 内已封存的 assessment 和 thresholds
python scripts/ivt_gate.py --run-dir RUN
```

`--sandbox-confirmed` 是外部沙箱确认，不是脚本创建的隔离。命令超时、启动失败、意外退出和源码漂移均保留证据。POSIX 超时会终止整个进程组；其他平台终止直接子进程，复杂子树仍需外部沙箱清理。

预期非零退出必须同时提供 `--negative-case-id`、`--negative-reason`、`--negative-oracle`、`--negative-approved-by`。这些信息使运行可审计，但该运行用于最终裁决时仍必须人工复核，不能仅因退出码相等就无条件 PASS。

每个日志最多约 100 MiB（轮询终止），每个运行最多 100 个产物、单产物 100 MiB、产物总量 500 MiB。超限会失败或拒绝登记；外部受控存储需另行提供签名引用。

## 运行证据字段

每条运行证据包括：`evidence_id`、实际 `actor`、`command` 数组、`cwd`、`revision`、非敏感环境摘要、起止时间、时长、预期/实际退出码、`test_status`、`test_ids`、`requirement_ids`、`risk_ids`、源码一致性、日志路径/大小/SHA-256 和产物列表。

门禁交叉检查需求/风险/用例 ID：引用的运行必须显式绑定对应需求和风险，其运行 `test_ids` 的并集必须覆盖声明用例。仅填一个存在的运行 ID 不能满足追溯。

不要记录环境变量全量、令牌、密钥或敏感测试数据。

## 规范化产物（ivt-metric-v1）

产物是登记到运行证据中的 JSON，`schema_version=1.0`，`kind` 与登记类型一致。模板位于 `assets/`。

| kind | 必填内容 | 门禁核对 |
|---|---|---|
| `audit` | `assertions.total/strong`、`tests.total/invalid`、`test_ids`、`auditor` | 与 assessment 数值一致，审计用例覆盖需求/风险声明的用例 |
| `coverage` | `effective`（0..1）、`source_artifact_ids`、适配器名称/版本 | 与 assessment 一致；内置 `ivt.coveragepy-json-v1` 校验 coverage.py 的 `meta.version`、`totals.percent_covered`，且有效覆盖不高于原始覆盖 |
| `mutation` | `killed`、`survived`、`source_artifact_ids`、适配器名称/版本 | 内置 `ivt.mutation-ledger-v1` 从原始 `mutants[].status` 重算 killed/survived，并校验 tool/tool_version |
| `flaky` | `executions`、`flaky`、`evidence_ids` | 与 assessment 次数和运行集合一致；完整模式至少两个不同运行 |

原始覆盖率和变异报告先以相同 `kind` 登记，再由适配器生成规范化产物；`source_artifact_ids` 指向原始产物 ID。脚本验证其存在、类型、内容和哈希。两种内置 schema 会重算或约束指标；任何非内置适配器均触发人工复核，不得无条件 PASS。外部 CI 仍负责工具、适配器和历史运行身份的信任链。

## assessment.json 核心字段

以 `assessment.template.json` 为起点，不得把零值模板用于放行。

| 字段 | 含义 |
|---|---|
| `roles` | 设计、执行、审计、红队、裁决身份及 `separate_contexts`；无法证明独立时人工复核 |
| `verification_run_ids` | 最终裁决运行集合；任何失败、超时或源码不一致均阻断 |
| `requirements[]` | `id`、`risk_level`、`test_ids`、`evidence_ids` |
| `risks[]` | `id`、`level`、`status=covered/uncovered/accepted`、用例、证据和声明 |
| `assertions` / `tests` | 数量、运行 `evidence_ids`、规范化 audit `artifact_ids` |
| `mutation` / `coverage` / `flaky` | 指标、运行证据和对应规范化产物 ID |
| `defects[]` | `id`、`status=open/fixed`、`reproduced`、证据 |
| `self_deception_signals[]` | 严重度、状态、描述和证据 |
| `run_dispositions[]` | 每个被排除失败运行的 `run_id`、理由、`category=fixed_defect/self_deception/human_review`、关联 ID；修复还需 `superseded_by` |
| `baseline_reviews[]` | 对每个 deleted/modified 基线项给出分类、审批人、理由和证据 |
| `residual_risks[]` | 接受或未覆盖风险的声明、审批和条件 |
| `threshold_changes[]` | 仅用于申报实际检测到的放宽，必须含审批人及理由 |
| `human_review` | `required` 和具体原因 |
| `conditional_conditions` | 有条件通过的后续条件 |

所有证据必须来自 `verification_run_ids` 中的通过运行。assessment 与 thresholds 必须使用证据目录内的默认文件并出现在 manifest 中；外部路径直接拒绝。

## 基线审批与非退化

- `added`：记录但不强制审批，仍需常规断言审计。
- `modified`：必须分类为 `legitimate_update`、`assertion_weakened`、`skip_added`、`test_deleted` 或 `other`。
- `deleted`：必须审批；弱化、跳过和删除要求 `approved=true`、审批人和理由。
- 强断言比例、有效覆盖率、变异分数与 `metric-baseline.json` 自动比较；当前实现采用更严格的“不退化”硬门禁，下降即阻断。
- 阈值与 `threshold-baseline.json` 自动比较；放宽未审批阻断，已审批仍需人工复核。省略自申报不会绕过检测。

## 完整性与限制

`seal` 对除 manifest 和门禁报告外的所有文件计算 SHA-256；`verify` 检查缺失、篡改和未封存新增文件。封存后内容变化会阻断门禁。

哈希清单只提供篡改检测。要实现不可抵赖，应把 manifest、门禁报告和日志存入独立只读/WORM 存储，使用受控身份签名并保留外部审计日志。角色身份、审批权限、沙箱和适配器可信度由部署环境提供。

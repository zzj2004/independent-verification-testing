# 独立测试策略

- 运行 ID / 模式：{{RUN_ID}} / {{MODE}}
- 测试设计角色：{{DESIGNER_ROLE}}
- 事实输入：{{FACT_INPUTS}}
- 明确排除的编码自评：{{EXCLUDED_SELF_CLAIMS}}

## 范围与风险优先级

{{SCOPE_AND_PRIORITIES}}

## 测试层次与选择理由

| 风险 ID | 单元 | 集成 | 契约 | E2E | 属性 | 变异/负向对照 | 故障注入 | 非功能 |
|---|---|---|---|---|---|---|---|---|
| {{RISK_ID}} | {{YES_NO}} | {{YES_NO}} | {{YES_NO}} | {{YES_NO}} | {{YES_NO}} | {{YES_NO}} | {{YES_NO}} | {{YES_NO}} |

## 环境、数据与完整执行命令

- 沙箱与隔离方式：{{SANDBOX}}
- 依赖/运行时版本：{{VERSIONS}}
- 测试数据及来源：{{TEST_DATA}}
- 全量命令：{{FULL_COMMAND}}
- 重跑与 flaky 方案：{{REPETITION_PLAN}}

## 测试有效性方案

{{MUTATION_AND_NEGATIVE_CONTROL_PLAN}}

## 无法覆盖的风险

{{UNCOVERED_RISKS}}

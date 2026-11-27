# Independent Verification Testing Skill

独立验证测试（Independent Verification Testing，IVT）Skill。用于在代码变更后分离测试设计、执行、审计、红队和裁决角色，冻结源码与测试基线，采集可复核证据，并通过质量门禁给出 `PASS`、`CONDITIONAL_PASS`、`BLOCK` 或 `HUMAN_REVIEW`。

## 最小验证

本项目没有第三方 Python 依赖，不需要 `pip install`。克隆仓库后直接运行：

```bash
python scripts/test_ivt.py
```

预期输出：

```text
Ran 22 tests
OK
```

GitHub Actions 会在 Python 3.10 和 3.12 上重复执行该命令。

## 解决什么问题

普通“AI 自己写代码、自己跑测试、自己说通过”的流程，容易出现以下问题：

- 只运行快乐路径或局部测试。
- 删除、跳过测试或弱化断言。
- 用 mock 替代核心逻辑。
- 覆盖率与测试有效性不符。
- 测试完成后源码发生变化，却沿用旧的通过证据。
- 失败重跑被隐藏，最终只保留成功结果。
- 自填质量指标，缺少原始报告和可复核证据。

本 Skill 将验证流程拆成独立角色，并把“需求—风险—用例—运行—原始报告—指标—裁决”绑定成可校验的证据链。

## 主要能力

- 六角色职责与权限隔离。
- `light` 和 `full` 两种验证模式。
- 源码、需求、契约和测试基线 SHA-256 快照。
- 真实命令执行与日志采集。
- 失败重跑、超时和源码漂移对账。
- 断言强度、有效覆盖率、变异分数、flaky 和无效测试检查。
- 自我欺瞒信号和未覆盖高风险检查。
- 阈值放宽与历史质量退化检测。
- 机器可读门禁报告与 Markdown 报告。
- 风险矩阵、测试策略、用例、缺陷和残余风险模板。

## 目录结构

```text
independent-verification-testing/
├── SKILL.md
├── README.md
├── LICENSE
├── .github/workflows/test.yml
├── references/
│   ├── roles-and-permissions.md
│   ├── workflow.md
│   ├── evidence-contract.md
│   ├── quality-gates.md
│   └── audit-checklists.md
├── assets/
│   ├── risk-matrix.md
│   ├── test-strategy.md
│   ├── test-case.json
│   ├── assessment-template.json
│   ├── audit-artifact.json
│   ├── coverage-artifact.json
│   ├── mutation-artifact.json
│   ├── flaky-artifact.json
│   ├── defect-report.md
│   ├── uncovered-risks.md
│   ├── quality-thresholds.json
│   └── gate-report.md
└── scripts/
    ├── ivt_evidence.py
    ├── ivt_gate.py
    └── test_ivt.py
```

## 环境要求

| 项目 | 要求 |
|---|---|
| Python | 3.10 或更高版本 |
| Python 依赖 | 无，仅使用标准库 |
| Node.js / npm | **不需要** |
| 操作系统 | Linux；其他平台需确认 Python 子进程和路径行为 |
| 沙箱 | 由调用方提供；本 Skill 不创建沙箱 |
| 覆盖率/变异工具 | 由项目提供；本 Skill 负责采集、校验和门禁 |
| 测试命令 | 项目自己的真实测试命令，如 `python -m unittest`、`pytest`、`npm test` |

本 Skill 没有 `package.json`，不能通过 `npm install` 安装。小红书发布流程使用的 `redskillhub-upload` CLI 由 npm 安装，但那是发布工具，不是本 Skill 的运行依赖。

## 安装方式

### 方式一：Skills 管理页上传

如果当前客户端提供 Skills 管理、上传或市场入口：

1. 打开客户端 Skills 管理页面。
2. 选择“上传 Skill”或“安装本地 Skill”。
3. 选择 `independent-verification-testing.zip`。
4. 确认名称和版本，完成安装。
5. 新建会话，使 Skill 被重新发现。

不同客户端的菜单名称可能不同；如果客户端不提供上传入口，使用下面的目录安装方式。

### 方式二：安装到 CodeArts Agent

将解压后的目录放到用户级或项目级 Skills 目录：

```bash
mkdir -p "$HOME/.codeartsdoer/skills"
unzip independent-verification-testing.zip -d /tmp
cp -R /tmp/independent-verification-testing "$HOME/.codeartsdoer/skills/"
```

最终结构必须为：

```text
$HOME/.codeartsdoer/skills/independent-verification-testing/SKILL.md
```

也可以在项目内使用本地 Skills 目录；具体路径以当前 CodeArts Agent 版本为准。

安装后新建会话，并检查 Skill 是否出现在可用 Skills 列表中。当前环境安装位置为：

```text
/root/.codeartsdoer/skills/independent-verification-testing
```

### 方式三：安装到其他支持 `SKILL.md` 的 Agent

将整个 `independent-verification-testing` 目录放到该平台文档规定的 Skills 目录，保持 `SKILL.md` 位于该目录根部，然后新建会话。

不同平台的 Skills 路径和发现规则不同，不要直接把 CodeArts Agent 的 `~/.codeartsdoer/skills` 当作所有平台的标准路径。

## 验证安装

运行创建者测试：

```bash
cd "$HOME/.codeartsdoer/skills/independent-verification-testing"
PYTHONDONTWRITEBYTECODE=1 python scripts/test_ivt.py
```

预期结果：

```text
Ran 22 tests
OK
```

查看 CLI 入口：

```bash
python scripts/ivt_evidence.py --help
python scripts/ivt_gate.py --help
```

静态校验依赖 `skill-authoring` 工具时可执行：

```bash
python "$HOME/.codeartsdoer/skills/skill-authoring/scripts/validate_skill.py" \
  --skill-path "$HOME/.codeartsdoer/skills/independent-verification-testing"
```

## 快速使用

在支持 Skill 的 Agent 中直接提出任务，例如：

```text
请使用 independent-verification-testing Skill，对当前变更执行独立验证测试。
场景：通用场景。
要求：使用 full 模式；先在干净沙箱中冻结源码和测试基线；
不得修改产品代码；生成完整证据包和门禁报告。
```

Agent 加载 `SKILL.md` 后会按以下主流程执行：

1. 初始化证据目录并冻结源码、需求、契约和测试基线。
2. 建立需求—风险—用例追溯。
3. 在外部沙箱中执行真实测试并登记原始报告。
4. 独立审计断言、覆盖、mock、flaky 和基线变化。
5. 执行变异、负向对照或故障注入。
6. 封存证据并运行质量门禁。
7. 输出未覆盖风险、缺陷复现和修复建议。

### 直接调用脚本

初始化运行：

```bash
python scripts/ivt_evidence.py init \
  --project-root /path/to/repo \
  --run-dir /path/to/evidence-run \
  --mode full \
  --risk-level high \
  --source-path src \
  --input-path requirements.md \
  --revision COMMIT_SHA \
  --metric-baseline /path/to/previous-run/gate-report.json
```

冻结测试基线：

```bash
python scripts/ivt_evidence.py freeze \
  --run-dir /path/to/evidence-run \
  --path tests
```

执行真实测试：

```bash
python scripts/ivt_evidence.py run \
  --run-dir /path/to/evidence-run \
  --evidence-id RUN-001 \
  --test-id CASE-001 \
  --requirement-id REQ-001 \
  --risk-id RISK-001 \
  --sandbox-confirmed \
  --timeout 1800 \
  --command python -m unittest discover -s tests -v
```

封存并裁决：

```bash
python scripts/ivt_evidence.py baseline --run-dir /path/to/evidence-run
python scripts/ivt_evidence.py seal --run-dir /path/to/evidence-run
python scripts/ivt_gate.py --run-dir /path/to/evidence-run
```

完整字段契约见 `references/evidence-contract.md`。

## 其他平台 Agent 如何调用

本 Skill 不绑定 CodeArts Agent。核心是 Markdown 指令加 Python 标准库脚本，能否使用取决于目标 Agent 的三种能力：

1. 是否能读取整个 Skill 目录；
2. 是否能注入或发现 `SKILL.md`；
3. 是否能执行 Python 脚本。

| Agent 类型 | 调用方式 | 自动化程度 |
|---|---|---|
| CodeArts Agent | 通过 Skills 管理页上传，或放入 CodeArts Skills 目录 | 完整 |
| 原生支持 `SKILL.md` 的其他 Agent | 放入该平台规定的 Skills 目录，新建会话后按名称调用 | 取决于其脚本和沙箱权限 |
| 仅支持自定义指令/规则的 Agent | 将 `SKILL.md` 作为规则或系统提示加载，并把 `references/`、`assets/`、`scripts/` 放在可读目录 | 需要手动批准脚本执行 |
| 支持仓库工具的 Agent | 在仓库中放置 Skill 目录，提示 Agent 读取 `SKILL.md` 并执行脚本 | 取决于终端权限 |
| 无文件系统或不能执行命令的聊天 Agent | 只能使用方法论和模板，无法自动采集并验证证据 | 不完整，不应声称门禁通过 |

### 通用调用协议

对于不原生发现 Skill、但能读取仓库和运行命令的 Agent，使用以下指令：

```text
请使用仓库中的 independent-verification-testing Skill。

1. 先完整读取 independent-verification-testing/SKILL.md。
2. 按需读取 references/ 下的规范，不要跳过证据契约和质量门禁。
3. 只读产品代码，不修改现有测试，不降低阈值。
4. 在外部沙箱中运行 scripts/ivt_evidence.py 和 scripts/ivt_gate.py。
5. 规范化产物和 assessment 必须使用模板，不能自填无证据指标。
6. 输出 gate-report.json、gate-report.md 和未覆盖风险。
```

### 平台适配建议

- **原生 Skills 平台**：优先使用平台的 Skills 发现机制，不要改写 `SKILL.md` 的 frontmatter。
- **规则/指令平台**：把 `SKILL.md` 作为规则内容，同时确保 Agent 能读取 `references`、`assets` 和 `scripts` 的绝对路径。
- **仅能执行有限命令的平台**：至少保留 `init`、`freeze`、`run`、`seal`、`gate` 五步；不能执行时，明确标注“非自动化辅助验证”。
- **云 IDE 或容器 Agent**：确认 Python 版本不低于 3.10，并为证据目录提供持久化存储。
- **无 Python 环境**：不能直接运行脚本；可由人工执行脚本或先把证据处理移植到目标语言，不能声称已完成机器门禁。

跨平台安装时，必须保留以下相对结构：

```text
SKILL.md
references/
assets/
scripts/
```

`SKILL.md` 中的脚本命令使用相对路径，因此不要只复制 `SKILL.md` 而遗漏其他目录。

## 边界与限制

- 本 Skill 不创建沙箱，不提供进程级隔离。
- 不提供覆盖率或变异测试引擎。
- 非内置报告适配器需要人工验证信任链。
- 没有历史质量基线时会触发人工复核。
- 角色身份、审批权限、沙箱和 CI 信任由外部环境提供。
- 哈希用于篡改检测，不等同于签名、WORM 存储或不可抵赖。
- 无文件系统或命令执行能力的 Agent 只能获得方法指导，不能完成自动证据链验证。

## 发布

- 华为云 Skills 市场：已发布。
- 小红书 Skill 市场：通过 `redskillhub-upload` CLI 的 Prod 流程发布；发布过程需要独立确认卡和明确提交。
- GitHub：目标仓库为 `zzj2004/independent-verification-testing`。

## 许可证

本项目采用 [MIT License](LICENSE)。
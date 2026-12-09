# AiScientist 使用手册

[English](README.md) · 中文

AiScientist 是实验室的研究控制台，网址 **https://aiscientist.eye.som.uci.edu**。你用自然语言描述想做的分析，
并附上数据；规划智能体（*PI*）会提出一个由已测试工具组成的计划，在你批准之前什么都不会运行。批准后，各步骤以你自己的
UCI HPC3 账号提交作业运行，答案、图、表和报告会回到对话里。

本手册逐个界面、逐步讲解。示例分析是对一个小鼠单细胞样本用 CellQC 做质控。截图中的蓝色编号框标出每一步所指的位置，
不属于页面本身。截图使用示例账号 `panteater`。界面上的按钮和标签是英文，本手册用 **粗体** 原样写出。

**你需要准备**

- 一个 UCI 邮箱，用来注册账号。
- 一个 HPC3 账号（UCInetID 和密码，带 Duo）。分析在 HPC3 上以你的账号运行。没有的话，向 UCI 的研究计算中心 RCIC 申请。
- 一个语言模型：实验室在 HPC3 上运行的模型，或你自己的 API key（例如 Claude 的 key）。见 [选择语言模型](#4-选择语言模型)。

**目录**

1. [登录或注册账号](#1-登录或注册账号)
2. [控制台总览](#2-控制台总览)
3. [连接 HPC3](#3-连接-hpc3)
4. [选择语言模型](#4-选择语言模型)
5. [添加数据](#5-添加数据)
6. [提问并审阅计划](#6-提问并审阅计划)
7. [查看运行过程](#7-查看运行过程)
8. [查看结果](#8-查看结果)
9. [管理对话](#9-管理对话)
10. [Files 页面 数据集 共享数据集和输出](#10-files-页面-数据集-共享数据集和输出)
11. [Runs 页面](#11-runs-页面)
12. [Account 页面 用量 预算 存储 密码](#12-account-页面-用量-预算-存储-密码)
13. [在 AI 助手里使用你的数据集 MCP](#13-在-ai-助手里使用你的数据集-mcp)
14. [System 页面](#14-system-页面)
15. [须知](#15-须知)

---

## 1. 登录或注册账号

### 登录

<img src="images/sign-in.webp" width="468" alt="登录页">

1. 输入用户名。
2. 输入密码。
3. 点 **Sign in**。

忘记密码可以请管理员重置。

### 注册账号

1. 在登录页点 **Create one with your UCI email**。

   <img src="images/create-account-link.webp" width="468" alt="注册账号的链接">

2. 填写表单后点 **Send verification code**：
   1. 自己取一个用户名；
   2. 你的 UCI 邮箱（必须以 `uci.edu` 结尾）；
   3. 至少 6 位的密码；
   4. **Send verification code**。

   <img src="images/register-form.webp" width="468" alt="注册表单">

3. 打开 AiScientist 发来的邮件，输入 6 位验证码（1），点 **Verify & sign in**（2）。验证码 15 分钟内有效；
   **Resend code** 会重新发送。

   <img src="images/verify-code.webp" width="468" alt="输入验证码">

账号就建好并已登录。

---

## 2. 控制台总览

<img src="images/console-overview.webp" width="900" alt="一次运行完成后的控制台">

1. **各个页面**：*Research*（本页：对话和运行）、*Files*（你的数据集和运行产出）、*Runs*（所有运行）、
   *System*（每个任务在哪里运行）和 *Account*。
2. **Connection & compute**：你的 HPC3 连接和语言模型。点标题可以收起。
3. **Chats**：每个问题或项目一个对话。**+** 新建对话。
4. **对话区**：你的消息、计划、每次运行的进度和答案。
5. **输入框**：提问或描述分析；对话附带的数据显示在它上方。
6. **Plan 和 Results 面板**：本对话的完整计划，以及最近一次运行的文件。顶栏最左和最右的两个按钮用来显示或隐藏侧栏。
7. **连接状态**：连上后显示 *Live* 和当前模型。
8. **你的账号**。

---

## 3. 连接 HPC3

所有分析都在 HPC3 上以你的账号运行，所以每次会话要先连接一次。没有连接时，Research 页左侧显示
**Connect to HPC3** 表单。

### 用密码和 Duo 连接

<img src="images/connect-form.webp" width="384" alt="Connect to HPC3 表单">

1. **UCInetID**：你的 UCI 登录名。主机保持 `hpc3.rcic.uci.edu`。
2. **Auth method**：选 *Password + Duo*。
3. **Password**：你的 UCInetID 密码。
4. **Duo approval**：Duo 用什么方式确认。
   - *Push*：在手机的 Duo Mobile 里批准推送。
   - *Phone call*：接电话并批准。
   - *Passcode*：会弹出一个输入验证码的小面板（见下）。
5. **Remember me**：保持勾选，会在 HPC3 上设置一个 SSH key，下次连接不用再输密码和 Duo。可以给这个 key 设一个口令。
6. **LLM endpoint**：本次会话用的语言模型（见 [选择语言模型](#4-选择语言模型)）。
7. 点 **Connect**，然后在 Duo 上批准。

如果选了 *Passcode*，会出现这个面板。输入 Duo Mobile 里的 6 位码（1），点 **Submit**（2）。

<img src="images/duo-passcode.webp" width="384" alt="Duo 验证码面板">

连接过程中，面板会依次列出各个阶段（SSH 登录、模型、需要 GPU 的集群模型还有 GPU 作业），直到显示 *Live*。
用自己的 API key 只需几秒；集群模型要等 HPC3 上有空闲 GPU，可能需要几分钟或更久。

### 用保存的 SSH key 连接

如果之前勾选过 *Remember me*，在 Auth method 里选 **Saved SSH key**（1），选中那个 key（2），如果设过口令就输入（3），
然后点 **Connect**（4）。不需要密码和 Duo。

<img src="images/connect-saved-key.webp" width="384" alt="用保存的 SSH key 连接">

### 连接之后

表单会收成 **Connection & compute**：

<img src="images/connected-card.webp" width="384" alt="连接卡片">

1. 以谁的身份连接、所用模型、GPU（如果有）以及会话在 HPC3 上正在做什么。
2. **LLM endpoint**：随时可以换模型。
3. 🖥 集群模型。
4. 🔑 你的 API key。
5. 模型在 UCI 之外时，提示你的提示词会发到哪里。
6. **Disconnect**：结束会话。
7. **Stop my GPU job**：结束集群模型占用的 GPU 作业，不再消耗你的 HPC3 额度。

---

## 4. 选择语言模型

**LLM endpoint** 下拉框里有：

- **实验室共享模型**：服务器提供时排在第一位。它在 HPC3 上运行，不用等 GPU，不出 UCI，对你免费，此时也是默认选项。
- **Cluster GPU · …**：实验室在 HPC3 上提供的开源模型，以你的账号提交 GPU 作业运行，需要等空闲 GPU。
- **你自己的 API key**（例如 *anthropic · claude-…*）：几秒就绪，费用由服务商向你的账户收取。
- **＋ Add your own API key…**

无论选哪种，你的数据文件和分析都留在 HPC3。用 API key 时，提示词（计划、结论文字、报告）会发给该服务商。第一次选
UCI 之外的模型时，AiScientist 会列出哪些内容会发出、哪些留在 UCI，请你点 **I understand — use this endpoint** 确认。

### 添加自己的 API key

点 🔑（或在下拉框里选 *＋ Add your own API key…*）：

<img src="images/api-keys-dialog.webp" width="650" alt="API endpoints 对话框">

1. 已保存的 endpoint：**Test** 检查 key，**Edit / rotate key** 修改，**Pause** 暂停使用，**Delete** 删除。
2. **Provider**：OpenRouter、Anthropic（Claude）、OpenAI、DeepSeek、Qwen、Moonshot、Google Gemini，或任何
   OpenAI 兼容的 endpoint。
3. **API key**：粘贴进来。AiScientist 在服务器上加密保存，只显示最后 4 个字符。
4. **Model for PI & Critic**：负责规划、评审每一步和写报告的模型。点输入框可以搜索该 endpoint 提供的模型。
5. **Model for the Scientist**（可选）：负责调用工具的模型。这里用便宜的模型最省钱。
6. **Use for this browser session only**：key 只保存在内存里，不存盘。
7. **Verify & save**。

想用 Claude 订阅每月附带的 API 额度，见 [Claude API key 指南](../claude_api_guide.md)（英文）。

### 集群模型

点 🖥 查看集群能提供的模型、大小以及是否已在 HPC3 上（1）。

<img src="images/cluster-models-dialog.webp" width="650" alt="集群模型对话框">

---

## 5. 添加数据

对话附带的数据以标签（chip）形式显示在输入框上方，下一次运行就用这些数据。可以上传新文件，也可以复用已有的数据集。

### 上传文件或文件夹

1. 点 **+ Data**（1），单个文件选 **Files**（2），整个文件夹（例如 Cell Ranger 输出文件夹）选 **Folder**（3）。
   也可以把文件或文件夹直接拖进对话。

   <img src="images/data-menu.webp" width="598" alt="+ Data 菜单">

2. 上传在后台进行（1）；**Cancel upload**（2）停止上传。网络断了的话，**Resume** 会从断点继续。

   <img src="images/folder-upload-progress.webp" width="598" alt="文件夹上传中">

   **Files** 页面会显示同一个上传和进度条：

   <img src="images/uploads-panel.webp" width="900" alt="Files 页面上的上传">

3. 上传完成后，数据集以标签形式附到对话上（1）。★ 表示主数据集；**×** 只是把它从对话上取下（数据集本身仍在 Files 里）。

   <img src="images/folder-chip.webp" width="538" alt="已附到对话的文件夹">

> **单细胞数据：** 上传 Cell Ranger 输出文件夹，不要带 BAM 文件，除非需要 nuclear fraction（细胞核比例）：只有 CellQC
> 的这张图读取 BAM，而且只有在请求里明确要 nuclear fraction 时，运行才会用到它。请包含矩阵文件夹（`filtered_feature_bc_matrix`、
> `raw_feature_bc_matrix` 或它们的 `.tar.gz`），不要只有 `.h5` 文件：去除环境 RNA 这一步读取的是这些文件夹。

### 使用已有的数据集

在输入框里输入 `@` 和名字的开头（1），然后在列表里点选（2）。

<img src="images/mention-dataset.webp" width="484" alt="用 @ 选择数据集">

也可以在 Files 页面附加数据集（见 [Files 页面](#10-files-页面-数据集-共享数据集和输出)）。一次运行最多使用 12 个数据集。

---

## 6. 提问并审阅计划

### 新建对话并提问

1. 点对话列表上方的 **+** 新建对话。

   <img src="images/new-chat-button.webp" width="384" alt="新建对话按钮">

2. 确认数据已附上（1），写下你的需求（2），点 **Send**（3）。

   <img src="images/ask-question.webp" width="484" alt="写下需求">

   写清楚用哪份数据、做什么分析、想要什么结果，知道物种的话也写上。例如：*"Run quality control on this mouse
   sample with CellQC and tell me how many cells pass the filters."*（用 CellQC 对这个小鼠样本做质控，告诉我有多少细胞通过过滤。）

3. PI 先读你数据的说明，再起草计划。**Run details** 一行显示它正在做什么。

   <img src="images/after-send.webp" width="900" alt="PI 正在起草计划">

### 读懂计划

计划出现在对话里：

<img src="images/plan-card.webp" width="504" alt="提出的计划">

1. **Proposed plan**：共几步，几个设置会原样传给工具。
2. **Datasets for this run**：每一步读哪份数据。
3. **步骤**：每一步用的工具及版本，以及它背后的 skill（经过测试的流程）。
4. **Run this plan**：开始运行。点它之前什么都不会运行。
5. **Open plan**：在侧栏里查看完整计划。
6. **Cancel**：放弃这个计划。
7. 也可以在输入框里回复来修改它。

**Plan** 面板显示所有细节：

<img src="images/plan-panel.webp" width="464" alt="侧栏里的计划">

1. 步骤标题。
2. 这一步要做什么（文字说明）。
3. 传给工具的设置，例如 CellQC 的阈值。
4. 预计时间和计算量。
5. 怎样用文字修改计划。
6. **Run this plan**。

### 修改计划

**直接点一个值** 就能修改：输入新值后按 Enter（Esc 取消）。改动原样生效，不经过模型，其他步骤不变。步骤标题也可以点击修改，
也可以删除某一步。

<img src="images/plan-edit-value.webp" width="440" alt="在计划上修改设置">

**或者用文字说明。** 在输入框里写下修改（1），点 **Send**（2）：

<img src="images/reply-change.webp" width="504" alt="用文字要求修改">

PI 修改计划后再给你看；改过的步骤标有 *Revised*，新值出现在设置里（1）：

<img src="images/plan-revised.webp" width="900" alt="修改后的计划">

如果是对计划的提问（*"Why this cutoff?"*），会得到回答，计划保持不变。

> **提示：** 修改 CellQC 阈值时，说出阈值名并给出数字：*"Set the mitochondrial cutoff to 15%"*、*"Set min_counts
> to 1000"*。如果回复说 *"Nothing was changed … Say it as a number"*，就按这种方式重新说一遍。

### 有部分需求做不了时

每一步都必须使用经过测试的工具。如果需求里有一部分没有对应的工具，计划会用 **Not available** 一行说明（2）并略去这一部分；
这个需求会记录下来交给团队。

<img src="images/plan-not-available.webp" width="504" alt="带 Not available 一行的计划">

### 运行

点 **Run this plan**（1）。

<img src="images/run-this-plan.webp" width="504" alt="Run this plan">

---

## 7. 查看运行过程

<img src="images/run-in-progress.webp" width="900" alt="运行中">

1. 计划的每一步都显示进度：先是 *Processing*，然后完成。
2. 运行行：当前步骤、它在 HPC3 上的 Slurm 作业、警告数（⚠）和已用时间。
3. **Stop** 停止运行（PI 还在规划时也可以停）。
4. 对话列表里这个对话标为 *Running*。
5. 连接卡片显示有运行正在 HPC3 上执行。

点运行行可以展开：各个 Slurm 作业的节点、CPU、内存和时限（2），下面是每一步的进度。

<img src="images/run-card-open.webp" width="564" alt="展开的运行详情和 Slurm 作业">

运行中刷新页面是安全的：运行在 HPC3 上继续，对话会显示进行到哪里。有时运行需要你做决定（例如某一步没成功后怎么继续），
这时对话里会出现一张带选项的卡片。

---

## 8. 查看结果

运行结束后，答案出现在对话里：

<img src="images/run-answer.webp" width="524" alt="运行完成后的答案">

1. **Run finished**：步骤数、Slurm 作业数、警告和总用时。
2. 答案：这里是 15,872 个细胞中有 14,651 个通过，每个过滤条件去掉了多少，双细胞、环境 RNA、需要复查的警告，
   以及结果数据集和它包含的内容。

答案下方：

<img src="images/run-results-block.webp" width="524" alt="运行的图、文件和费用">

1. **Download all results (.zip)**：报告、图、表和运行记录。
2. 图和结果数据集。*Saved to my data* 表示该数据集已在 Files → Datasets 里，之后的对话可以直接用。
3. **Run resources and cost**：预估与实际用量的对比。

### 浏览所有文件

**Results** 面板列出这次运行的全部文件：

<img src="images/results-panel.webp" width="447" alt="Results 面板">

1. **zip**：下载全部。
2. **Re-run a step**：修改某一步后重新运行（见下）。
3. **Files**：文件列表，分为 Report、Figures、Tables、Data 和 Process。
4. **Preview**：预览你点的文件。
5. **Figures**。
6. **Tables**。
7. **Full screen**：面板铺满整个窗口。

点一个文件就能预览。图、表和 PDF 直接在页面里打开；下载箭头保存文件。

<img src="images/preview-figure.webp" width="900" alt="全屏预览一张图">

<img src="images/preview-table.webp" width="447" alt="预览一张表">

<img src="images/preview-pdf.webp" width="900" alt="全屏预览报告幻灯片">

### 追问或重跑某一步

在同一个对话里继续问即可：PI 知道运行过什么、得出了什么。想修改某一步重跑，点 **Re-run a step**，在输入框里写下改动（2）；
它会重跑对应的步骤并更新报告。

<img src="images/rerun-step.webp" width="440" alt="Re-run a step">

---

## 9. 管理对话

<img src="images/chat-menu.webp" width="581" alt="对话菜单">

1. 新建一个对话分组。
2. 对话上的 **⋯** 打开菜单。
3. **Rename chat…** 重命名，或把对话移到某个分组。也可以把对话拖到分组上。
4. **✕** 删除对话：会停止其中的运行，并从服务器上删除对话及其运行结果；你的数据集仍保留在 Files 里。

**+ Data** 旁边的 **Image** 可以给消息附图（PNG、JPEG、WebP 或 GIF，最多 5 张，每张 7.5 MB 以内），也可以直接粘贴或拖到输入框里。

---

## 10. Files 页面 数据集 共享数据集和输出

### 你的数据集

<img src="images/files-datasets.webp" width="900" alt="Files：Datasets">

1. **Datasets**（你的上传和保存的结果）、**Shared**（实验室的数据集）和 **Outputs**（运行的产出）。
2. 按名字、类型或对话搜索。
3. 勾选数据集，然后
4. **Use selected** 把它们附到当前对话。
5. **Preview** 查看数据集的内容。
6. **Metadata** 查看它的描述。
7. **Download**。
8. **Use** 把这一个数据集附到当前对话。
9. **Delete**。
10. 如果没有运行再用到它，会在哪天删除（见 [须知](#15-须知)）。

**Preview** 在服务器上只读取有限的一部分，所以大文件也能很快打开：VCF 的表头和前几条记录，`.h5ad` 的细胞、基因和元数据列，
表格的前几行，文件夹里的文件。

<img src="images/dataset-preview.webp" width="900" alt="数据集预览">

**Metadata** 是数据集的 Croissant 格式描述，系统自动起草。请检查，尤其是标着 *check* 的部分：

<img src="images/dataset-metadata.webp" width="770" alt="数据集的元数据">

1. 测得的信息：文件、大小、校验和。
2. 优先要检查的内容。
3. **Description**：数据是什么、怎样产生的。
4. **License**：谁可以复用。
5. **Save**。
6. **croissant.json**：下载这份描述。
7. 是否是有效的 Croissant。

元数据里不要填写病人的姓名或标识，也不要填服务器路径。

### 共享数据集

**Shared** 标签页是实验室为所有账号维护的数据集，例如人眼细胞图谱（HECA）。它们原地读取，不占你的存储，也不会被删除。

<img src="images/files-shared.webp" width="900" alt="Files：Shared">

1. 使用的版本：*latest* 跟随最新发布的版本，选具体版本号则固定在那个版本。
2. **Use**：把整个数据集附到当前对话。
3. 数据集的 **Metadata** 和 **Changelog**。
4. **Preview** 预览其中一个文件。
5. **Use this file**：只附这一个文件。

### 运行产出

你的运行写出的所有内容，最新的在前：可以搜索（1）；每次运行（2）列出结果数据集、**Preview**、`croissant.json` 和
**Results (.zip)**。

<img src="images/files-outputs.webp" width="900" alt="Files：Outputs">

---

## 11. Runs 页面

<img src="images/runs-list.webp" width="900" alt="Runs 页面">

1. 按问题、状态、运行 id 或日期搜索。
2. **Usage**：这次运行的模型调用和预估费用，按步骤和模型分列。
3. **Timing**：时间花在哪里的技术记录。
4. **Files**：这次运行的文件。
5. **Results (.zip)**。
6. **Delete**：从服务器删除这次运行的报告、图、表和记录。

<img src="images/run-usage.webp" width="900" alt="一次运行的用量">

---

## 12. Account 页面 用量 预算 存储 密码

### API 用量和预算

<img src="images/account-usage.webp" width="900" alt="Account：API usage">

1. **API usage**、**Storage** 和 **Password**。
2. **Manage API keys**。
3. 本计费周期：你的 API key 的预估花费、token、调用次数和预算；下面有每日花费以及按模型、运行和对话的明细。

这些数字是 AiScientist 根据自己的记录估算的。key 实际花了多少，以服务商控制台为准。

再往下可以为你的 API key 设置 **Budget**：

<img src="images/account-budget.webp" width="900" alt="预算表单">

1. 你的套餐每月的 API 额度（美元）。
2. 计费周期在每月哪一天重置。
3. 用到额度的百分之多少时提醒你。
4. 可选的硬上限（美元）。
5. 到达硬上限时：每次新运行前先问你，或在周期重置前阻止新运行。

用实验室共享模型或集群模型的运行在这里不计费，也不受限制。

### 存储

<img src="images/account-storage.webp" width="900" alt="Account：Storage">

1. **On the server**：你的数据集和运行产出，以及每个数据集的删除日期。每个账号有 150 GB。
2. **On HPC3**：运行计算的地方，那里的文件是临时的。

### 密码

输入当前密码（1），新密码输两次（2、3），点 **Update password**（4）。

<img src="images/account-password.webp" width="900" alt="修改密码">

---

## 13. 在 AI 助手里使用你的数据集 MCP

你选的 AI 助手（Claude Code、IDE 里的助手、脚本）可以通过 Model Context Protocol（MCP）列出、搜索和读取你的数据集
及结果的元数据，并预览其中的表格。它看到的和你在 Files 里看到的完全一样，不多不少。这一部分在 **Files → Datasets** 的最下面。

<img src="images/mcp-section.webp" width="900" alt="MCP token 部分">

1. 给 token 起个名字，例如 *my laptop*。
2. **Allow running tools**：允许助手为已完成的运行写报告，用你会话的模型，费用记在那次运行上。只想读取就不要勾选。
3. **Create token**。

<img src="images/mcp-token-created.webp" width="900" alt="新建的 MCP token">

1. 现在就复制 token：它只显示这一次。
2. 把 AiScientist 加到 Claude Code 的命令。其他 MCP 客户端使用地址 `https://aiscientist.eye.som.uci.edu/mcp`，
   请求头 `Authorization: Bearer <token>`。
3. 不再使用的 token 请 **Revoke**；用它的客户端会立即失效。

---

## 14. System 页面

**System** 页面展示一次运行在 AiScientist 中经过的环节（请求、计划、你的审阅、各步骤、结论核查、撰写、报告）、
参与的智能体，以及每个工具在哪里运行。带编号的圆点表示正在运行的任务；这里是在 HPC3 上运行的 CellQC。

<img src="images/system-graph.webp" width="900" alt="工作流图">

图下方是正在运行的任务和最近几分钟内结束的任务：

<img src="images/system-runs.webp" width="734" alt="正在运行的任务">

---

## 15. 须知

- **数据去向。** 你的文件和分析都留在 UCI：在 AiScientist 服务器和 HPC3 上。用 UCI 之外的 API key 时，提示词会发给该服务商。
- **数据集删除。** 数据集自添加或最后一次被运行使用起保留 90 天；被运行使用会重新计算 90 天。删除前 7 天会在网站上并通过邮件通知你。
  共享数据集不会被删除。
- **存储。** 每个账号在服务器上有 150 GB。
- **费用。** 用自己的 API key 时由服务商向你收费；对话标题栏和 Account → API usage 显示预估费用。集群模型以你的 HPC3 账号运行 GPU 作业；
  **Stop my GPU job** 可以结束它。
- **上传。** 中断的上传会从断点继续。
- **运行中刷新页面** 是安全的。
- **求助。** 联系实验室的 AiScientist 管理员，或在 [GitHub](https://github.com/RCHENLAB/AiScientist/issues) 上提 issue。

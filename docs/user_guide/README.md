# AiScientist user guide

English · [中文](README.zh-CN.md)

AiScientist is the lab's research console at **https://aiscientist.eye.som.uci.edu**. You describe an
analysis in plain words and attach your data. A planning agent (the *PI*) proposes a plan made of
tested tools; nothing runs until you approve it. The steps then run as jobs under your own UCI HPC3
account, and the answer, figures, tables and a report come back to the chat.

This guide walks through every screen, step by step. The example analysis is quality control of one
mouse single-cell sample with CellQC. Numbered blue boxes in the screenshots mark what a step refers
to; they are not part of the page. The screenshots use the example account `panteater`.

**What you need**

- A UCI email address, to create an account.
- An HPC3 account (your UCInetID and password, with Duo). The analysis runs there, under your account.
  If you have none, request one from RCIC, UCI's research computing center.
- A language model: one the lab runs on HPC3, or your own API key (for example a Claude key). See
  [Choose the language model](#4-choose-the-language-model).

**Contents**

1. [Sign in or create an account](#1-sign-in-or-create-an-account)
2. [The console at a glance](#2-the-console-at-a-glance)
3. [Connect to HPC3](#3-connect-to-hpc3)
4. [Choose the language model](#4-choose-the-language-model)
5. [Add your data](#5-add-your-data)
6. [Ask, and review the plan](#6-ask-and-review-the-plan)
7. [Watch the run](#7-watch-the-run)
8. [Read the results](#8-read-the-results)
9. [Manage your chats](#9-manage-your-chats)
10. [Files: datasets, shared datasets and outputs](#10-files-datasets-shared-datasets-and-outputs)
11. [Runs](#11-runs)
12. [Account: usage, budget, storage, password](#12-account-usage-budget-storage-password)
13. [Use your datasets from an AI assistant (MCP)](#13-use-your-datasets-from-an-ai-assistant-mcp)
14. [The System page](#14-the-system-page)
15. [Good to know](#15-good-to-know)

---

## 1. Sign in or create an account

### Sign in

<img src="images/sign-in.webp" width="468" alt="The sign-in page">

1. Type your username.
2. Type your password.
3. Click **Sign in**.

Forgot your password? An admin can reset it.

### Create an account

1. On the sign-in page, click **Create one with your UCI email**.

   <img src="images/create-account-link.webp" width="468" alt="The link to create an account">

2. Fill in the form, then click **Send verification code**:
   1. a username of your choice;
   2. your UCI email address (it must end in `uci.edu`);
   3. a password of at least 6 characters;
   4. **Send verification code**.

   <img src="images/register-form.webp" width="468" alt="The registration form">

3. Open the email AiScientist sent you, type the 6-digit code (1) and click **Verify & sign in** (2).
   The code is valid for 15 minutes; **Resend code** sends a new one.

   <img src="images/verify-code.webp" width="468" alt="Entering the verification code">

Your account is created and you are signed in.

---

## 2. The console at a glance

<img src="images/console-overview.webp" width="900" alt="The console with a finished run">

1. **Sections.** *Research* (this page: chats and runs), *Files* (your datasets and what runs
   wrote), *Runs* (every run), *System* (where each task is running) and *Account*.
2. **Connection & compute.** Your HPC3 connection and the language model. Click the title to fold it
   away.
3. **Chats.** One chat per question or project. **+** starts a new chat.
4. **The chat.** Your messages, the plans, the progress of each run and its answer.
5. **The message box.** Ask a question or describe an analysis; the data attached to the chat is
   shown just above it.
6. **Plan and Results panel.** The whole plan of the chat, and the files of its last run. The two
   buttons at the far ends of the top bar show or hide the side panels.
7. **Connection status.** *Live* and the model in use when you are connected.
8. **Your account.**

---

## 3. Connect to HPC3

Every analysis runs on HPC3 under your own account, so you connect once per session. The
**Connect to HPC3** form is on the left of the Research page whenever you are not connected.

### With your password and Duo

<img src="images/connect-form.webp" width="384" alt="The Connect to HPC3 form">

1. **UCInetID**: your UCI login name. Leave the host as `hpc3.rcic.uci.edu`.
2. **Auth method**: *Password + Duo*.
3. **Password**: your UCInetID password.
4. **Duo approval**: how Duo should ask you.
   - *Push*: approve the notification in Duo Mobile on your phone.
   - *Phone call*: answer the call and approve.
   - *Passcode*: a small panel opens for the code (below).
5. **Remember me**: leave it ticked to set up an SSH key on HPC3, so next time you can connect
   without password and Duo. You can protect the key with a passphrase.
6. **LLM endpoint**: the language model for this session
   (see [Choose the language model](#4-choose-the-language-model)).
7. Click **Connect**, then approve Duo.

If you chose *Passcode*, this panel appears. Type the 6-digit code from Duo Mobile (1) and click
**Submit** (2).

<img src="images/duo-passcode.webp" width="384" alt="The Duo passcode panel">

While it connects, the panel lists each stage (SSH login, the model, the GPU job when a cluster
model needs one) until it reads *Live*. With your own API key this takes seconds; a cluster model
waits for a free GPU on HPC3, which can take minutes or longer.

### With a saved SSH key

If you ticked *Remember me* before, choose **Saved SSH key** as the auth method (1), pick the key
(2), type its passphrase if you gave it one (3) and click **Connect** (4). No password or Duo is
needed.

<img src="images/connect-saved-key.webp" width="384" alt="Connecting with a saved SSH key">

### When you are connected

The form folds into **Connection & compute**:

<img src="images/connected-card.webp" width="384" alt="The connection card">

1. Who you are connected as, the model, the GPU (if any) and what the session is doing on HPC3.
2. **LLM endpoint**: switch the model at any time.
3. 🖥 the cluster models.
4. 🔑 your API keys.
5. A reminder of where your prompts go when the model is outside UCI.
6. **Disconnect** ends the session.
7. **Stop my GPU job** ends the GPU job a cluster model holds, so it stops using your HPC3
   allocation.

---

## 4. Choose the language model

The **LLM endpoint** box offers:

- **The lab's shared model**, listed first when the server keeps one: it runs on HPC3, there is no
  GPU to wait for, nothing leaves UCI and it costs you nothing. It is then the default.
- **Cluster GPU · …**: open models the lab serves on HPC3. They run as a GPU job under your
  account and wait for a free GPU.
- **Your own API keys** (for example *anthropic · claude-…*): ready in seconds; the provider bills
  your account.
- **＋ Add your own API key…**

With either choice, your data files and the analysis stay on HPC3. With an API key, the prompts
(the plan, the text of the findings, the report) go to that provider. The first time you choose an
endpoint outside UCI, AiScientist lists what is sent and what stays, and asks you to confirm with
**I understand — use this endpoint**.

### Add your own API key

Click 🔑 (or choose *＋ Add your own API key…*):

<img src="images/api-keys-dialog.webp" width="650" alt="The API endpoints dialog">

1. Your saved endpoints: **Test** checks the key, **Edit / rotate key** changes it, **Pause** stops
   using it, **Delete** removes it.
2. **Provider**: OpenRouter, Anthropic (Claude), OpenAI, DeepSeek, Qwen, Moonshot, Google Gemini, or
   any OpenAI-compatible endpoint.
3. **API key**: paste it. AiScientist stores it encrypted on the server and only ever shows its last
   4 characters.
4. **Model for PI & Critic**: the model that plans, judges each step and writes the report. Click
   the box to search the models the endpoint serves.
5. **Model for the Scientist** (optional): the model that makes the tool calls. A cheaper model here
   saves the most.
6. **Use for this browser session only**: the key is kept in memory and not saved.
7. **Verify & save**.

To use the monthly API credits of a Claude subscription, see the
[Claude API key guide](../claude_api_guide.md).

### Cluster models

Click 🖥 to see the models the cluster can serve, their size and whether they are on HPC3 (1).

<img src="images/cluster-models-dialog.webp" width="650" alt="The cluster models dialog">

---

## 5. Add your data

A chat's data is shown as chips above the message box; the next run uses it. You can add new files,
or reuse a dataset you already have.

### Upload files or a folder

1. Click **+ Data** (1), then **Files** (2) for single files or **Folder** (3) for a folder, such as a
   Cell Ranger output folder. You can also drop files or folders onto the chat.

   <img src="images/data-menu.webp" width="598" alt="The + Data menu">

2. The upload runs in the background (1); **Cancel upload** (2) stops it. If the connection drops,
   **Resume** continues from where it stopped.

   <img src="images/folder-upload-progress.webp" width="598" alt="A folder upload in progress">

   The **Files** page shows the same upload with a progress bar:

   <img src="images/uploads-panel.webp" width="900" alt="The upload on the Files page">

3. When it is done, the dataset is attached to the chat as a chip (1). ★ marks the main dataset;
   **×** takes it off the chat (the dataset itself stays in Files).

   <img src="images/folder-chip.webp" width="538" alt="The uploaded folder attached to the chat">

> **Single-cell data:** upload the Cell Ranger output folder without the BAM file, unless you want the
> nuclear fraction: only that CellQC plot reads it, and a run uses it only when you ask for the nuclear
> fraction. Include the matrix folders (`filtered_feature_bc_matrix`, `raw_feature_bc_matrix`, or
> their `.tar.gz`), not only the `.h5` files: ambient-RNA correction reads the folders.

### Use a dataset you already have

Type `@` and the start of its name in the message box (1), then click it in the list (2).

<img src="images/mention-dataset.webp" width="484" alt="Picking a dataset with @">

You can also attach datasets from the Files page (see [Files](#10-files-datasets-shared-datasets-and-outputs)).
A run can use up to 12 datasets.

---

## 6. Ask, and review the plan

### Start a chat and ask

1. Click **+** above the chat list for a new chat.

   <img src="images/new-chat-button.webp" width="384" alt="The new chat button">

2. Check that your data is attached (1), write what you want (2) and click **Send** (3).

   <img src="images/ask-question.webp" width="484" alt="Writing the request">

   Say which data, which analysis and what result you want, and the species if you know it. For
   example: *"Run quality control on this mouse sample with CellQC and tell me how many cells pass
   the filters."*

3. The PI reads a description of your data and drafts a plan. The **Run details** line shows what it
   is doing.

   <img src="images/after-send.webp" width="900" alt="The PI drafting the plan">

### Read the plan

The plan appears in the chat:

<img src="images/plan-card.webp" width="504" alt="A proposed plan">

1. **Proposed plan**: how many steps, and how many settings are passed to the tools exactly as
   written.
2. **Datasets for this run**: the data each step reads.
3. **The steps**: each with its tool and version, and the skill (the tested procedure) behind it.
4. **Run this plan** starts it. Nothing runs before you click it.
5. **Open plan** shows the whole plan in the side panel.
6. **Cancel** drops the plan.
7. Or reply in the message box to change it.

The **Plan** panel shows every detail:

<img src="images/plan-panel.webp" width="464" alt="The plan in the side panel">

1. The step's title.
2. What the step will do, in words.
3. The settings passed to the tool, such as the CellQC cutoffs.
4. The estimated time and compute.
5. How to change the plan in words.
6. **Run this plan**.

### Change the plan

**Click a value** to change it directly, type the new value and press Enter (Esc cancels). The change
is applied as written, without the model; the other steps stay as they are. You can also click a
step's title, or remove a step.

<img src="images/plan-edit-value.webp" width="440" alt="Editing a setting on the plan">

**Or say it in words.** Type the change in the message box (1) and click **Send** (2):

<img src="images/reply-change.webp" width="504" alt="Asking for a change in words">

The PI revises the plan and shows it again; the changed step is marked *Revised* and the new value
appears in the settings (1):

<img src="images/plan-revised.webp" width="900" alt="The revised plan">

A question about the plan (*"Why this cutoff?"*) gets an answer and leaves the plan as it is.

> **Tip:** to change a CellQC cutoff, name it and give the number: *"Set the mitochondrial cutoff to
> 15%"*, *"Set min_counts to 1000"*. If the reply says *"Nothing was changed … Say it as a number"*,
> rephrase it that way.

### When part of a request cannot be done

Every step must use a tested tool. If part of your request has none, the plan says so in a
**Not available** line (2) and leaves it out; the request is recorded for the team.

<img src="images/plan-not-available.webp" width="504" alt="A plan with a Not available line">

### Run it

Click **Run this plan** (1).

<img src="images/run-this-plan.webp" width="504" alt="Run this plan">

---

## 7. Watch the run

<img src="images/run-in-progress.webp" width="900" alt="A run in progress">

1. Each step of the plan shows where it stands: *Processing*, then done.
2. The run line: the current step, its Slurm job on HPC3, warnings (⚠) and the time so far.
3. **Stop** stops the run (also while the PI is still planning).
4. The chat is marked *Running* in the list.
5. The connection card says a run is executing on HPC3.

Click the run line to open it: the Slurm jobs with their node, CPUs, memory and time limit (2), and
below them the progress of each step.

<img src="images/run-card-open.webp" width="564" alt="The run details with its Slurm jobs">

Reloading the page during a run is safe: the run continues on HPC3 and the chat shows where it
stands. Sometimes a run needs your decision (for example how to go on after a step that did not
work); it then shows a card with the choices in the chat.

---

## 8. Read the results

When the run finishes, the answer appears in the chat:

<img src="images/run-answer.webp" width="524" alt="The answer of a finished run">

1. **Run finished**: the number of steps and Slurm jobs, the warnings and the total time.
2. The answer: here, 14,651 of 15,872 cells pass, what each filter removed, the doublets, the
   ambient RNA, the warnings to review, and the result dataset with what it holds.

Below the answer:

<img src="images/run-results-block.webp" width="524" alt="Figures, files and cost of the run">

1. **Download all results (.zip)**: the report, figures, tables and the run's record.
2. The figures, and the result datasets. *Saved to my data* means the dataset is in Files →
   Datasets, ready for a later chat.
3. **Run resources and cost**: the estimate against what the run actually used.

### Browse every file

The **Results** panel lists all the files of the run:

<img src="images/results-panel.webp" width="447" alt="The Results panel">

1. **zip**: download everything.
2. **Re-run a step**: change one step and run it again (below).
3. **Files**: the list, grouped into Report, Figures, Tables, Data and Process.
4. **Preview**: the file you clicked.
5. **Figures**.
6. **Tables**.
7. **Full screen**: the panel over the whole window.

Click a file to preview it. Figures, tables and PDFs open in place; the download arrow saves the file.

<img src="images/preview-figure.webp" width="900" alt="A figure previewed full screen">

<img src="images/preview-table.webp" width="447" alt="A table previewed">

<img src="images/preview-pdf.webp" width="900" alt="The report slides previewed full screen">

### Ask a follow-up, or re-run a step

Keep asking in the same chat: the PI knows what was run and what it found. To redo one step with a
change, click **Re-run a step** and describe the change in the message box (2); it re-runs the right
step and updates the report.

<img src="images/rerun-step.webp" width="440" alt="Re-run a step">

---

## 9. Manage your chats

<img src="images/chat-menu.webp" width="581" alt="The chat menu">

1. Make a new group of chats.
2. **⋯** on a chat opens its menu.
3. **Rename chat…**, or move the chat to a group. You can also drag a chat onto a group.
4. **✕** deletes the chat. It stops a run in it and removes the chat and its run results from the
   server; your datasets stay in Files.

You can attach images to a message with **Image** next to **+ Data** (PNG, JPEG, WebP or GIF, up to
5 images of 7.5 MB each), or paste or drop them onto the message box.

---

## 10. Files: datasets, shared datasets and outputs

### Your datasets

<img src="images/files-datasets.webp" width="900" alt="Files: Datasets">

1. **Datasets** (your uploads and saved results), **Shared** (the lab's datasets) and **Outputs**
   (what your runs wrote).
2. Search by name, type or chat.
3. Tick datasets, then
4. **Use selected** attaches them to the open chat.
5. **Preview** shows what a dataset holds.
6. **Metadata** shows how it is described.
7. **Download**.
8. **Use** attaches this one dataset to the open chat.
9. **Delete**.
10. When the dataset will be removed if no run uses it (see [Good to know](#15-good-to-know)).

**Preview** reads a bounded part on the server, so even a large file opens quickly: a VCF's header
and first records, an `.h5ad`'s cells, genes and metadata columns, a table's first rows, a folder's
files.

<img src="images/dataset-preview.webp" width="900" alt="A dataset preview">

**Metadata** is a description of the dataset in the Croissant format, drafted automatically. Check
it, especially the parts marked *check*:

<img src="images/dataset-metadata.webp" width="770" alt="The metadata of a dataset">

1. What was measured: files, size, checksums.
2. What to check first.
3. **Description**: what the data is and how it was produced.
4. **License**: who may reuse it.
5. **Save**.
6. **croissant.json**: download the description.
7. Whether it is valid Croissant.

Never enter a patient's name or identifier, or a server path, in the metadata.

### Shared datasets

The **Shared** tab holds datasets the lab maintains for every account, such as the Human Eye Cell
Atlas (HECA). They are read in place, never count toward your storage and are never removed.

<img src="images/files-shared.webp" width="900" alt="Files: Shared">

1. The version to use: *latest* follows the newest published version, a version label keeps that one.
2. **Use**: attach the whole dataset to the open chat.
3. **Metadata** and the **Changelog** of the dataset.
4. **Preview** one file.
5. **Use this file**: attach just that file.

### Outputs

Everything your runs wrote, newest first: search (1), and for each run (2) its result datasets,
**Preview**, `croissant.json` and **Results (.zip)**.

<img src="images/files-outputs.webp" width="900" alt="Files: Outputs">

---

## 11. Runs

<img src="images/runs-list.webp" width="900" alt="The Runs page">

1. Search by question, status, run id or date.
2. **Usage**: the model calls and estimated cost of the run, by step and by model.
3. **Timing**: a technical record of where the time went.
4. **Files**: the run's files.
5. **Results (.zip)**.
6. **Delete**: removes the run's report, figures, tables and record from the server.

<img src="images/run-usage.webp" width="900" alt="The usage of one run">

---

## 12. Account: usage, budget, storage, password

### API usage and budget

<img src="images/account-usage.webp" width="900" alt="Account: API usage">

1. **API usage**, **Storage** and **Password**.
2. **Manage API keys**.
3. This billing cycle: the estimated spend of your API keys, tokens, calls and your budget, with the
   daily spend and a breakdown by model, run and chat below.

The figures are estimates from AiScientist's own record. Your provider's console is the
authoritative source for what a key spent.

Further down, set a **Budget** for your API key:

<img src="images/account-budget.webp" width="900" alt="The budget form">

1. Your plan's monthly API credit, in USD.
2. The day the billing cycle resets.
3. When to warn you, in % of the credit.
4. An optional hard limit, in USD.
5. What happens at the hard limit: ask before each new run, or block new runs until the cycle
   resets.

Runs on the lab's shared model or a cluster model cost you nothing here and are never limited.

### Storage

<img src="images/account-storage.webp" width="900" alt="Account: Storage">

1. **On the server**: your datasets and run outputs, with each dataset's removal date. Each account
   has 150 GB.
2. **On HPC3**: where your runs compute. Their files there are temporary.

### Password

Type your current password (1), the new one twice (2, 3) and click **Update password** (4).

<img src="images/account-password.webp" width="900" alt="Changing the password">

---

## 13. Use your datasets from an AI assistant (MCP)

An AI assistant you choose (Claude Code, an IDE assistant, a script) can list, search and read your
datasets' and results' metadata and preview their tables, through the Model Context Protocol (MCP).
It sees exactly what you see in Files, nothing more. The section is at the bottom of **Files →
Datasets**.

<img src="images/mcp-section.webp" width="900" alt="The MCP token section">

1. Name the token, for example *my laptop*.
2. **Allow running tools** lets the assistant also write a finished run's report, with your
   session's model, billed to that run. Leave it off to only read.
3. **Create token**.

<img src="images/mcp-token-created.webp" width="900" alt="A new MCP token">

1. Copy the token now: it is shown only once.
2. The command that adds AiScientist to Claude Code. Any other MCP client uses the address
   `https://aiscientist.eye.som.uci.edu/mcp` with the header `Authorization: Bearer <token>`.
3. **Revoke** a token you no longer use; a client using it stops working at once.

---

## 14. The System page

The **System** page shows how a run goes through AiScientist (request, plan, your review, the steps,
the claim audit, the write-up, the report), which agents take part, and where each tool runs. A
numbered dot marks a task running now; here, CellQC on HPC3.

<img src="images/system-graph.webp" width="900" alt="The workflow graph">

Below the graph, the tasks running now and those finished in the last minutes:

<img src="images/system-runs.webp" width="734" alt="Tasks running now">

---

## 15. Good to know

- **Where your data goes.** Your files and the analysis stay at UCI: on the AiScientist server and on
  HPC3. With an API key outside UCI, the prompts go to that provider.
- **Dataset removal.** A dataset is kept 90 days from when it was added or last used by a run; using
  it in a run starts the 90 days again. You are told 7 days before a removal, on the site and by
  email. Shared datasets are never removed.
- **Storage.** Each account has 150 GB on the server.
- **Cost.** With your own API key, the provider bills you; the chat header and Account → API usage
  show the estimate. A cluster model runs as a GPU job under your HPC3 account; **Stop my GPU job**
  ends it.
- **Uploads.** An interrupted upload resumes where it stopped.
- **Reloading the page** during a run is safe.
- **Help.** Ask the lab's AiScientist admins, or open an issue on
  [GitHub](https://github.com/RCHENLAB/AiScientist/issues).

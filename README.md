# EMRG · Liflex

[Русский](README.ru.md) · [Original EMRG by argszero](https://github.com/argszero/emrg) · [MIT](LICENSE)

This Windows source fork keeps EMRG's feedback loop. You decide which revision runs.
A request can start work immediately. The agent prepares a local Git change, records
checks and brings it to **Изменения** (Changes). Your chats stay available during review.
You can comment, request another pass, defer, reject or accept a specific revision.
GitHub issues, votes and pull requests are optional.

## What makes this fork different

- **The owner decides.** The agent can prepare a requested edit, a self-improvement or an upstream adaptation. Approval applies to the revision you reviewed. Send conditions and feedback back to the agent for another pass.
- **Public code, local profile.** The fork publishes source and optional panels. Chat history, keys and model choices stay on your machine. The provider you configure receives the request and the context you share.
- **A working Git checkout.** Local changes, publishing to this fork and contributing upstream are independent decisions. Personal modules stay in Liflex.

## Start

Use the [Windows guide](docs/windows-fork.md) to create the **EMRG Liflex** shortcut. The shortcut opens EMRG's original dark React workspace from this Git checkout. Vite transforms the TSX in memory when Electron starts. No installer or manual build is needed. Accepting an update switches the same clean folder to a local branch.
Russian is the default language. Choose **Настройки → Оформление → Язык** to change it. Open the ⇄ button on the left. In **Провайдеры**, enter an OpenAI-compatible base URL, model names and an optional API key.
Pick separate defaults for chats and improvement. Model choices are local. Each selected
endpoint receives the request and its context. Switching a chat model affects the next turn.

## Working with the fork

- Use the original sessions, editor, attachments and interactive terminal. Find the model picker above the input.
- Ask a tool-capable chat model to change EMRG. It can find tracked source, read it and submit edits to Changes for review without a separate background model.
- Describe delegation preferences in chat. The agent should clarify an ambiguous scope. Confirm the text and scope in chat. Inspect saved rules in **Провайдеры** and explicitly enable any additional providers that may receive delegated work.
- Open **⇄ Изменения** to request a fork edit or start an improvement cycle. For edits, list
  the files the selected background provider may see. The running version stays separate.
- Ask the agent to check the original project, or open **Изменения → Проверить оригинал**.
  **Проверять ежедневно** checks on enable and once a day while the app runs. It is off by default.
  This contacts the public Git repository. The check itself uses no model and does not upload chats.
  Read the commit list and review notes. Ask the agent to adapt a conflicting update in a separate
  checkout. Protected runtime changes require a tested integration branch and your decision.
  The fork never pushes to the original project automatically.
- When upstream history changes, review the differences and optionally skip that version. This keeps local code and earlier file exclusions intact.
- Desktop scheduled tasks still use the isolated local scheduler. The original 0.4.47
  cross-session delivery tools and timer are inactive in this profile.
- Install [optional panels](docs/modules.md) from the public fork. Preview drafts locally. Commit the panel locally before enabling it.
  Personal additions stay separate from proposals for the original project.
## Applying updates

The controller waits for active work to finish. React updates load in the open window. Electron host changes relaunch the window automatically and restore the session, composer drafts, editor tabs and pending review comments. Finish pending attachments and forms, and close idle terminal tabs before switching. Rollback keeps chat history.

Commit manual UI edits locally and choose **Изменения → Перечитать исходники**. Inspect the diff before approving code that runs as your user.

This is a development build. See [commands and limits](docs/fork-reference.md),
[verification](docs/fork-acceptance.md) and [architecture](docs/fork-architecture.md).
The original project and its contributors retain their own process and attribution.

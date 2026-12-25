# EMRG · Liflex

[Русский](README.ru.md) · [Original EMRG by argszero](https://github.com/argszero/emrg) · [MIT](LICENSE)

This Windows source fork keeps EMRG's feedback loop. You decide which revision runs.
A request can start work immediately. The agent prepares a local Git change, records
checks and brings it to **Изменения** (Changes). Your chats stay available during review.
You can comment, request another pass, defer, reject or accept a specific revision.
GitHub issues, votes and pull requests are optional.

## Start

Use the [Windows guide](docs/windows-fork.md) to create the **EMRG Liflex** shortcut. The shortcut opens EMRG's original dark React workspace from this Git checkout. Vite transforms the TSX in memory when Electron starts. No installer or manual build is needed. Accepting an update switches the same clean folder to a local branch.
Open **Settings → Провайдеры и модели** or the ⇄ button on the left. In **Провайдеры**, enter an OpenAI-compatible base URL, model names and an optional API key.
Pick separate defaults for chats and improvement. Model choices are local. Each selected
endpoint receives the request and its context. Switching a chat model affects the next turn.

## Working with the fork

- Use the original sessions, editor, attachments and interactive terminal. Find the model picker above the input.
- Ask a tool-capable chat model to change EMRG. It can find tracked source, read it and submit edits to Changes for review without a separate background model.
- Describe delegation preferences in chat. The agent should clarify an ambiguous scope. Confirm the text and scope in chat. Inspect saved rules in **Провайдеры** and explicitly enable any additional providers that may receive delegated work.
- Open **⇄ Изменения** to request a fork edit or start an improvement cycle. For edits, list
  the files the selected background provider may see. The running version stays separate.
- Check upstream on demand. Conflicts and unsupported changes require manual review.
  The fork never pushes to the original project automatically.
- When upstream history changes, review the differences and optionally skip that version. This keeps local code and earlier file exclusions intact.
- Install [optional panels](docs/modules.md) from the public fork. Preview drafts locally. Commit the panel locally before enabling it.
  Personal additions stay separate from proposals for the original project.
- A supported update waits for active work, then reconnects the window. Rollback keeps
  current chat records. Inspect the diff before approving code that will run as your user.

This is a development build. See [commands and limits](docs/fork-reference.md),
[verification](docs/fork-acceptance.md) and [architecture](docs/fork-architecture.md).
The original project and its contributors retain their own process and attribution.

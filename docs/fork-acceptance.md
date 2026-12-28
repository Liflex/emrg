# Приёмка / Acceptance

[Приёмка исправлений и самопроверка](#defect-acceptance) · [Матрица инициатив и личности](#initiative-acceptance) · [English summary](#initiative-acceptance-en)

<a id="defect-acceptance"></a>
## Приёмка каждого дефекта и исправления

1. Зафиксируйте воспроизводимый симптом. Оцените, может ли EMRG сам заметить нарушение, исследовать причину в исходниках, подготовить предложение, проверить исправление и повторить проверку после перезапуска. Для каждого шага запишите подтверждённый результат. Укажите первый шаг без подтверждения, ручной способ его выполнить и оставшиеся слепые зоны.
2. Выберите минимальный поведенческий сценарий со штатным путём исполнения на синтетических данных. Задайте ожидаемый результат из контракта независимо от кода и добавьте разрешённый контроль там, где проверяете отказ. Независимо проверьте один и тот же сценарий на старой версии, исправленном коммите и с преднамеренно внесённым дефектом. Старая и намеренно испорченная версии должны воспроизвести нарушение, исправленная должна пройти. Повторите проверку исправленной версии после перезапуска изолированного контроллера. Если встроенная проверка непригодна, укажите конкретную причину и покройте поведение целевым регрессионным тестом. Отдельно отметьте шаги, которые не удалось выполнить.
3. Сверьте изменения фикстур и утверждений с исходным контрактом. Сохраните проверки отказов, разрешённые контроли и наблюдаемый результат штатного кода. Сравнение двух значений, вычисленных одним и тем же кодом, не подтверждает поведение. Привяжите команды, результаты, независимую проверку и решение владельца к точному проверенному Git-коммиту. После изменения кандидата повторите затронутые проверки и получите новое решение.

### Диагностика владельца

- При включённых локальных наблюдениях откройте **На разбор → Инициативы → Локальные наблюдения**. Для встроенной проверки видно «Нарушена проверяемая гарантия» или «Недоступно» и версия, зарегистрировавшая событие. Успех не создаёт строку. Старая строка не подтверждает состояние новой версии.
- Для свежего результата отправьте отдельным сообщением в обычном чате владельца `Проведи самопроверку EMRG` или `Разбери диагностику EMRG`. Команды работают и при выключенных наблюдениях. Модель передаёт точную команду в `emrg_local self_check`. Шесть сценариев охватывают учёт за 24 часа, выбор документа и откат Личности, отключение рефлексии, точную отмену и повтор запроса. Для каждого сбоя сопоставьте ожидаемое поведение с отслеживаемыми исходниками через `emrg_local read` и зафиксируйте, удалось ли подтвердить причину.
- Запросите исправление отдельным сообщением, например `Разбери сбой usage_24h в исходном коде и предложи исправление учёта за последние 24 часа`. Откройте карточку локального предложения в **Изменениях**, просмотрите файлы и diff и сверьте доказательства с редакцией кандидата. Применение требует отдельного решения владельца в интерфейсе.

### Расширение встроенных проверок

При добавлении сценария в [`self_checks.py`](../emrg/fork/self_checks.py) обновите `SELF_CHECKS` в [`observations.py`](../emrg/fork/observations.py) и трёхъязычные подписи `initiative.event.*`. В [`owner.py`](../emrg/fork/owner.py) зарегистрируйте тот же код в `_SELF_CHECK_GUIDE` с минимальным списком отслеживаемых путей, ожидаемым поведением и способом его проверить. Сохраняйте фиксированный перечень исходов `_SELF_CHECK_OUTCOMES` (`regression`, `unavailable`) и явный отказ для неизвестных кодов и исходов. Проверьте согласованность списков, вывод находок в чате, наблюдения на синтетическом сбое и отказ при недоступном сценарии. [Сценарии и ограничения самопроверок](self-checks.md).

Use a fresh Windows 11 account or a private temporary directory and a temporary Desktop.
Never load a real profile into a test installation. From the repository run

```powershell
uv sync --frozen
npm.cmd --prefix emrg/gui ci
npm.cmd --prefix emrg/gui/renderer ci
npm.cmd --prefix emrg/gui/renderer run typecheck
npm.cmd --prefix emrg/gui/renderer run build
uv run --no-sync pytest -q tests -k fork --ignore=tests/fixtures
npm.cmd --prefix emrg/gui/renderer test -- ChangesPanel ProvidersPanel ModulesPanel
node --test emrg/gui/test/fork-client.test.js emrg/gui/test/fork-start.test.js
```

1. Use a disposable Git clone for source mode. Run Enable-Source.ps1 with a temporary profile and Desktop before building any renderer. Confirm the application loads without renderer/dist. Verify a new branch in the same folder after approval and rollback. For prepared mode, follow [Windows preparation](windows-fork.md) with a new root whose name contains
   spaces and Cyrillic. Pass `-Desktop $root` to the shortcut script. Launch twice.
   Confirm one original EMRG window with the navigation rail and composer. Open the queue via ⇄.
   Check the editor, file attachment, project read and terminal from the session context menu.
   During a turn request a source reload. Check the last delta, live terminal hold, restored
   tabs and another successful turn after closing the terminal.
2. Configure two models on a loopback OpenAI-compatible simulator. Leave the key blank.
   Choose a chat model and a different improvement model. Enable the version panel.
   Write a draft, close the window and reopen. Check both choices and the draft.
3. Return two distinct content chunks and a final stop. Check that the entire reply
   remains visible. Ask for a change to one sample documentation file. Return JSON
   containing a summary and complete replacement text under files. Inspect the diff.
4. Send another slow message. Accept the proposal before the reply finishes.
   Check the waiting state, both complete messages and a new generation. Roll back.
   The generation advances again and both messages remain.
5. Exercise cancellation, retry after failure, simultaneous clients and an interrupted
   upgrade separately. Inspect the current generation, pending queue and previous reference.
   A partial run never establishes full recovery. Repeat provider checks separately
   with a live account only after owner consent.

Результаты для имитатора не подтверждают работу с реальным провайдером.
Проверяйте отдельно восстановление после аварии, принятие условия, конфликт обновлений
и отсутствие внешней передачи. Не сохраняйте в Git журналы, ключи и историю чатов.

## Conversation checks

Use a synthetic tool-capable provider. Ask for a scoped delegation preference and a
source proposal in chat. Check the rule in Providers, a cross-provider call only to
an enabled recipient, and a pending diff in Changes while the working copy stays
clean. Disable the recipient and confirm a later turn cannot select it. Verify a
scheduled run receives neither the rule nor the project chat memory. Interrupt the
test bridge and verify the next call reconnects without replaying decisions. Test
a generation change with the panel closed and check that outdated writes fail.

## Review queue regressions

Run tests/test_fork_review_flow.py, tests/test_fork_imports.py and the ChangesPanel
and ModulesPanel renderer tests. In a disposable source installation draft a comment,
enable the version panel, return to the same revision and recheck without a model.
Confirm that the text survives, the diff is unchanged and no update is applied.
Accept during a synthetic stream and disable the module while waiting. The response
must finish. A fresh decision must be required before the new code can run.

## Live window rehearsal

Use an isolated source profile. Write a chat draft and a review comment, open an
unsaved file and switch to a commit with a visible CSS or TSX change. Check the
same Electron process, restored tabs, untouched files and full drafts. Change the
preload and confirm automatic relaunch. Invalid renderer code must leave the
working window intact. A provider edit must postpone the refresh until saved or reset.

## Upstream review rehearsal

Use synthetic profiles and a disposable Git clone. Check manual and opted-in
daily comparisons, unchanged tips, failed fetches, expiry after another decision,
direct imports of excluded paths and rejection of unverified core changes.
Compare the adapted Git tree with an independently merged tree. Verify the
active checkout, chats and modules stay unchanged. For editor changes check
a clean refresh, unsaved text, delayed reads and two origins with the same path.
Run the original scheduled-message tests separately from the isolated desktop tests.

<a id="initiative-acceptance"></a>
## Инициативы, личность и журнал · матрица демонстрации

Используйте одноразовый стенд Windows с вымышленными проектами, отдельным рабочим деревом и временным рабочим столом. До запуска согласуйте бюджет и допустимую задержку чата. Для каждого результата запишите фактическую ревизию исходников, поколение, контрольную сумму окна, код стенда, способ запуска и версию оценщика. После смены запишите прежнюю и новую привязку. Храните свидетельства вне Git, без содержимого чатов, частных путей и ключей. Таблица описывает воспроизводимые проверки и границы текущего кода. Результат живого показа фиксируется по свидетельствам именно этого запуска.

| Этап · версия | Стенд и запуск | Результат или критерий | Ограничение |
| --- | --- | --- | --- |
| А · исходная версия, задачи 1–3 | Окно и терминал одной установки. Создайте поручение из формы и чата, вызовите `/notes`, перезапустите, повторите доставку, смените модель. Отдельно отмените вымышленное поручение и удалите очередь у подтверждённого. | При повторе одна запись. Отмена и потеря различимы после перезапуска, подтверждение видно в правильном проекте. Синтетические проверки — `test_fork_notes.py`, `test_fork_intake.py`, `test_fork_client.py`. | Проверьте сжатие, независимую доставку и видимость в исходном окне отдельно. |
| Б · базовая версия, 4–5 | `test_fork_observations.py`, `test_fork_initiative.py`, `test_fork_initiative_runtime.py`. Включите локальные наблюдения после прогона без наблюдения. Сравните повтор одного сбоя с отдельными эпизодами. Затем испытайте паузу, поздний результат и недоступный маршрут. | Сводки без частного текста, пропуск выключенного интервала, одна аренда, сохранённый расход и блокировка старого результата. | Автоматический Codex ждёт `unbounded` до первого вызова. Синтетический маршрут не подтверждает расход или задержку живого провайдера. |
| Б · закреплённая гипотеза и исходная ревизия, 6–7 | `test_fork_precedents.py`, `test_fork_council.py`, `test_fork_initiative_research.py`. Дайте контроль с пропущенным отчётом и блокирующим возражением. | Три разных участника, три отчёта, шесть перекрёстных рецензий до правки. Обоснованное возражение блокирует опыт. | Набор записанных отчётов проверяет ход консилиума. Живая экспертиза требует трёх допустимых моделей и бюджета. |
| Б · отображённый маршрут, расход и идентичность | `test_fork_initiative_runtime.py`, `test_fork_initiative_cycle.py`, `test_fork_initiative_research.py`. Смените HTTP-адрес или ключ после чтения настроек. Верните в ответе эхо ID, два совпадающих нормализованных ID, сменившийся ID или некорректный счётчик. Прервите отправку с неизвестным результатом. | Старый `route_snapshot` возвращает `stale`. Эхо отклоняется даже при совпадении с корректным запрошенным ID. Непроверяемый учёт даёт `unbounded`. Для неизвестной доставки сохраняются резерв и блокировка, в том числе после Stop/Resume и перезапуска. При изменении поколения или основания проверяйте повторную привязку результатов. | Локальные резервы и заявленные ID не измеряют счёт провайдера и не удостоверяют содержимое модели. |
| Б · база и проверенная редакция копии, 8–10 | `test_fork_laboratory.py`, `test_fork_initiative_cycle.py`, `test_fork_challenge.py`, `test_fork_initiative_integration.py`. В одноразовой копии воспроизведите подтверждённую потерю и расхождение активной записи. Оставьте исправный и отменённый примеры. | Доверенный наблюдатель различает исходы на повторных базовых и изменённых примерах. Неисправный, повторённый и скрывающий потерю патчи отвергаются. Исправление проверяют две разные модели в свежих сеансах. При отключённой изоляции опыт блокируется. | Для живого самоисправления EMRG должен сам получить основание, вызвать разрешённую модель, проверить патч и вывести карточку. Синтетическая интеграция и ответ модели по отдельности этого не подтверждают. |
| Б · общая база и лабораторные варианты, 8–10 и 14 | `test_fork_initiative_research.py`, `test_fork_trials.py`, `tests/initiative_lab`. Для чтения замените данные с теми же метаданными, смените проект. Для зависимости используйте скрытую связь, совпадение имён и третий запрещённый проект. Подайте также только успешные наблюдения. | Считайте реальные повторные операции чтения и проверьте свежесть. Для зависимости проверьте допустимость использованных данных. При равном исходе выбирается простой способ. Текущие опыты по этим темам не создают карточку к установке. | Лабораторный пример не устанавливает выигрыш на новых задачах с живой моделью. |
| В · точная редакция карточки, 11 | `test_fork_initiative_cards.py`. Дайте условие, измените набор модулей или отзовите основание при ожидающей доставке. Попытайтесь принять предыдущую редакцию. | Новая редакция требует проверки и нового согласия. Отказ от цели учитывается при новом исследовании. Старая кнопка и удалённое основание не дают продолжить применение. | Сохранение карточки или подготовка коммита оставляет изменение в ожидании. |
| В · однофайловая карточка, 11 | `test_fork_initiative_cards.py`, `ChangesPanel.test.tsx`. Откройте проверенную карточку с одним файлом и запросите доработку с комментарием. | Частичное принятие скрыто. Комментарий сохранён в карточке. Доработка запрошена для показанной редакции. | Проверка компонента использует имитацию транспорта. |
| В · установленный стабильный загрузчик, 12 | `test_fork_shortcut.py`, `test_fork_authority.py`, `test_fork_launcher.py`. Проверьте оба ярлыка на путях вне системной кодовой страницы и неизменность существующей ссылки после повторной установки. Выполните независимый Stop при закрытом окне и Stop/Resume между проверками контроллера. | Старый допуск отозван, расход сохранён. Лабораторные проверки изоляции и независимый клиент проверяются отдельно. | **BLOCKED** для защищённой активации штатным запуском: изолированная граница между процессом кандидата и полномочиями установки не предоставлена. |
| В · допуск исходников до импорта, 12–13 | `test_fork_authority.py`, `test_fork_initiative_switch.py`, `test_fork_recovery.py`, `test_fork_delivery.py`. Проверьте перенос защищённого файла между путями, карточку с новым кодом, инициативный `HEAD` без записи выбора, обычное обновление upstream и ручную ревизию. | Оба пути переноса проверяются. Известный инициативный коммит без выбора для текущего поколения остановлен до импорта. Проверенная обычная правка использует штатную смену и восстановление. При неудачном старте предыдущая ревизия выбирается один раз в новом поколении. Ручная незарегистрированная редакция доступна. | Синтетический допуск и живое подтверждение окна проверяются отдельно. |
| В · поколения до и после, 13 | `test_fork_initiative_switch.py`, `test_fork_recovery.py`. Затем проверьте исходное Electron-окно. Примите обычную редакцию во время другого разрешённого ответа. Испытайте позднюю задачу, занятое окно, дрейф Git и модулей, прерванный старт и переподключение. | Совпали коммит, поколение и загруженное окно. Новый ход продолжает задачу. React обновляется на месте, main/preload вызывают перезапуск. Отдельно сверяются черновики, редактор, комментарии, сохранность новой записи при откате и отсутствие повтора согласия. | Проверки запуска и журнала без подтверждения окна оставляют живую доставку открытой. Защищённый откат требует границы ОС. |
| В · версия оценщика и семейства, 14–15 | `test_fork_initiative_archive.py`, `tests/initiative_lab/test_transfer.py`, `tests/initiative_lab/test_acceptance.py`. Заморозьте бюджет, исходный код, отбор и закрытые семейства. Сравните повторы базы, инструкцию, дополнительные попытки, линейный поиск, архив и обмен выводами. | `assess` разделяет `replay` и `live`, принимает только свидетельства своей ревизии, поколения и стенда. Архив выбирает до трёх проверенных ссылок в копию. Сравнение переноса требует равных бюджетов и новых семейств. | Синтетический пилот проверяет протокол. Преимущество архива и рекурсивное улучшение этим не установлены. |
| Центр · редакция документов и показанный получатель | `test_fork_persona.py`, `test_fork_knowledge.py`, `test_fork_persona_context.py`, `test_fork_persona_map.py`. На двух одноимённых проектах измените и восстановите вымышленный документ. Сотрите его с зависимой редакцией через предпросмотр. Смените снимок перед подтверждением. Перезапустите контроллер с прежней моделью и проверьте доступ к знаниям. | Каскад включает затронутые редакции и сохраняет независимые. Смена редакции требует нового предпросмотра, чужая область блокирует каскад. Карта остаётся при выключенных знаниях. Модельный поиск после перезапуска требует нового согласия, а модельная запись после подбора и при продолжении его ответа отклоняется. | Воспроизводимые тесты используют синтетическую отправку. Согласие в реальном диалоге и влияние на поведение модели требуют отдельного наблюдения. |
| Центр · ответ и одноразовое решение в окне | `test_fork_persona_delivery.py`, `TranscriptView.test.tsx`, `daemonBridge.test.ts` и `approval-route.test.js`. Проверьте личный ответ и дополнение к квитанции правки. Смените чат во время подтверждения, повторите старое решение после разрыва связи. | Оригинальный сокет получает ответ один раз. В постоянной истории остаются сообщение владельца и служебная строка. Другое соединение или новая модель не получает личный ответ. Решение привязано к исходной доставке и не воспроизводится. | Проверки транспорта и живой системный диалог дают отдельные свидетельства. |
| Журнал · независимая активная версия | `test_fork_feature_log.py`, `test_fork_feature_log_bridge.py`, `FeatureLog.test.tsx`. Измените рабочий каталог после запуска, затем запросите черновик с устаревшей версией карточки или каталога. Уберите каталог из активного тестового коммита. | Только активный Git-объект даёт каталожный текст. Старый токен предпросмотра отклоняется. Локальная история доступна при отсутствии каталога. Для локальной записи создаётся общий черновик без её частных полей. | Локальная пометка и предпросмотр не создают внешней публикации. |
| Боковая панель и статистика | `ForkPanel.test.tsx`, `OwnerStatistics.test.tsx`, `Shell.test.tsx`. В одноразовом окне пройдите кнопки с клавиатуры, введите вымышленный комментарий к карточке, затем откройте «Журнал» двумя путями. Проверьте «Статистику» в обычном и узком окне с длинным списком сеансов. | Старые ярлыки доступны, фокус возвращается к кнопке, комментарий остаётся в карточке. Итоги двух областей сверяются на одном 24-часовом окне. Строка без сеанса и замеры с прочерком различимы. При потере связи или ожидании смены версии переход отключается. | Состояния React проверяются на синтетических данных. Размеры, прокрутка и фокус нативного диалога проверяются в Electron. |
| Исходное окно · ревизия до и после, 15 и центр | Запустите указанные ниже тесты окна. В Electron проверьте русский язык, клавиатуру, видимость действий, «Личность», «Знания» и «Журнал функций». Создайте вымышленную карточку, отметьте её, откройте предпросмотр, закройте и вернитесь к пометке. | Результаты Vitest сохраняют прежнюю ревизию окна. Реальные TSX/preload-правки меняют её. Пометка сохраняется локально. Черновик из карточки не содержит частных полей. Копирование требует отдельного действия. | Vitest и мок IPC не заменяют подтверждение оригинального Electron-окна. |

Для запуска матрицы с уже установленными зависимостями из проверяемого дерева:

```powershell
& .venv/Scripts/python.exe -B -m pytest -q -p no:cacheprovider tests/test_fork_docs.py tests/test_fork_feature_log.py tests/test_fork_feature_log_bridge.py tests/initiative_lab
node -e 'require("./emrg/gui/fork-client").windowRevision("emrg/gui").then(console.log)'
npm.cmd --prefix emrg/gui/renderer run test -- src/components/ChangesPanel.test.tsx src/components/Initiatives.test.tsx src/components/ForkPanel.test.tsx src/components/PersonaPanel.test.tsx src/components/FeatureLog.test.tsx src/lib/windowHandoff.test.ts
node -e 'require("./emrg/gui/fork-client").windowRevision("emrg/gui").then(console.log)'
npm.cmd --prefix emrg/gui/renderer run typecheck
```

Запускайте перечисленные в таблице группы отдельно. Для лабораторных сценариев используйте одноразовую Windows-среду с AppContainer, для тестов личности — временный корень вне Git. В примере свежести отдельным критерием служит отклонение варианта, пропустившего изменение. Считайте чтения только на одинаковых входах. Отсутствие собственной записи о живом запуске означает `NOT RUN`. Частичный комплект живых свидетельств оставляет проверку `BLOCKED`, наблюдаемый отказ отмечается `FAIL`. Поля и допустимые источники свидетельств определены в [`REQUIRED_CHECKS`](../tests/initiative_lab/acceptance.py).

<a id="initiative-acceptance-en"></a>
### English summary

Use the [matrix](#initiative-acceptance) on a disposable Windows installation. Tie each receipt to the tested revision, generation and stand. Automated trials exercise scope, quotas, controls and status classification. Live provider and Electron receipts are required for live acceptance and stay outside Git. Protected activation is blocked in the stock launcher. See [operator controls](windows-fork.md#owner-controls) and the [persona plan](superpowers/plans/2026-12-27-persona.md).

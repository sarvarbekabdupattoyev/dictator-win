[English](README.md) | [O'zbekcha](README.uz.md) | **Русский**

# Dictator for Windows

![Dictator для Windows, ИИ-агент с Telegram и Deep Memory](site/assets/og.png)

Dictator — бесплатный ИИ-агент для Windows с открытым кодом. Поручите ему работу с приложениями, Chrome и файлами, попросите пересказать переписку в Telegram или запустить задачу по расписанию. [Hermes Agent](https://github.com/NousResearch/hermes-agent) работает на самом ПК или в изолированной среде Docker. Задачи можно отправлять из приложения или через собственного Telegram-бота.

[Скачать для Windows](../../releases/latest) · [Сайт на русском](https://diktator.uz/ru/) · [Справка для ИИ-агентов](site/llms.txt) · [Конфиденциальность](PRIVACY.md)

## Что умеет Dictator

- **Управление Windows и Chrome.** Работает с файлами и приложениями через Windows UI Automation, ищет информацию в Chrome, смотрит календарь Outlook и управляет напоминаниями.
- **Быстрая работа в приложениях.** Агент выполняет всю задачу за один вызов (до 12 шагов, остановка на первой ошибке), находит кнопку по названию и узнаёт, что изменилось, из ответа самого действия, поэтому обращается к модели гораздо реже. Необязательный быстрый движок на Rust отвечает за горячую клавишу диктовки, микрофон и UI Automation.
- **Изоляция в Docker.** Hermes можно запустить в контейнере Debian через Docker Desktop с отдельной рабочей областью и управляемым доступом к сети. В нативном режиме у агента права вашего пользователя Windows.
- **Аккаунт Telegram и бот.** Агент ищет сообщения в разрешённых чатах, составляет сводки и отвечает по вашим правилам. Через личного бота можно давать задания с телефона, пока ПК включён.
- **Deep Memory и интерактивный граф.** При включении Hindsight и PostgreSQL хранят извлечённые факты и граф памяти на вашем ПК. Если выбрана облачная модель, для извлечения фактов её поставщику могут отправляться фрагменты беседы.
- **Фоновые задачи.** Таймеры, повторяющиеся задачи и наблюдение за выбранными чатами Telegram. Действия агента видны в журнале.
- **Модели и расширения.** Можно выбрать облачную или локальную модель, подключить инструменты MCP и включить отдельные элементы из проверенных наборов навыков в нативном режиме. Доступна и локальная диктовка Whisper.

Это независимый порт [Telegram Dictator для macOS](https://github.com/TelegramMessenger/Dictator) на Windows.
Для обратной связи используйте [GitHub Issues](../../issues), [почту](mailto:abdupattoyevsarvar@gmail.com) или [Telegram](https://t.me/sarvarbekabdupattoyev).

## Установка

Скачайте `Dictator-Setup-<версия>.exe` со страницы [**Releases**](../../releases/latest) и запустите его
(Windows 10 1809+ или Windows 11, 64-бит). Установщик небольшой (~6 МБ) и всё остальное скачивает сам.
Он работает на узбекском, английском и русском.

Что спрашивает установщик, по порядку:

1. **Доступ** — «для всех пользователей» (запрос UAC, рекомендуется) или «только для меня».
2. **Разрешения** — микрофон (голосовой ввод), запуск вместе с Windows, не давать компьютеру засыпать, пока агент
   работает, и как агент управляет компьютером: полный доступ (native) или изоляция (Docker).
3. **AI-модель** — подписка ChatGPT, Claude, OpenAI, OpenRouter, Grok, Ollama Cloud, локальная Ollama (вы
   выбираете модель), LM Studio или «позже».
4. **Модель речи** — Whisper (с видеокартой NVIDIA автоматически `large-v3-turbo`, иначе `small`).
5. **Необходимые компоненты** — агент Hermes, ускорение на GPU NVIDIA (если есть видеокарта), глубокая память на этом
   ПК, Docker Desktop (режим изоляции), команды `dictator` в PATH, ярлык на рабочем столе.

После этого установщик сам, больше ничего не спрашивая, скачивает и проверяет:

| Что | Откуда | Проверка |
|---|---|---|
| uv 0.13.5 | github.com/astral-sh/uv | фиксированный SHA-256 |
| Python 3.12.15 | github.com/astral-sh/python-build-standalone | фиксированный SHA-256 |
| Библиотеки Python | PyPI | хеши из `uv.lock` |
| Среда Visual C++ (если её нет или она старше 14.40) | Microsoft (aka.ms) | подпись Authenticode (Microsoft) |
| Hermes Agent | github.com/NousResearch/hermes-agent | официальный установщик, фиксированный коммит |
| Модель Whisper | huggingface.co (Systran / mobiuslabs) | — |
| Глубокая память (Hindsight + PostgreSQL) | PyPI (`hindsight-api-slim` 1.1.0) | фиксированная версия |
| Ollama + модель (если выбрана) | github.com/ollama/ollama, ollama.com | фиксированный SHA-256 |
| Docker Desktop (если выбран) | winget | хеш из манифеста winget |

В зависимости от скорости интернета это занимает 5–20 минут. Если Python или библиотеки установить не удалось,
установщик останавливается, ничего не скопировав, — Dictator, который не запускается, не останется.

Программа ставится в `C:\Program Files\Dictator`, ваши данные — в `%LOCALAPPDATA%\Dictator`. При установке поверх
уже настроенного Dictator ваши настройки (провайдер, язык, режим) сохраняются, дополняется только недостающее.
При удалении (Параметры → Приложения) спрашивается, удалять ли и ваши данные.

**SmartScreen:** у установщика пока нет цифровой подписи, поэтому Windows может показать «Windows protected your
PC» — выберите *More info → Run anyway*. Файл можно сверить с `SHA256SUMS.txt` из релиза:

```powershell
Get-FileHash .\Dictator-Setup-*.exe -Algorithm SHA256
```

Тихая установка (для IT): `Dictator-Setup-<версия>.exe /VERYSILENT /PROVIDER=chatgpt /WHISPER=auto /MODE=native` —
все параметры перечислены в начале [installer/dictator.iss](installer/dictator.iss).

При первом запуске Dictator показывает пошаговую настройку:
1. На странице **Модель** выберите провайдера:
   - **Подписка ChatGPT (вход через Codex)**: нажмите *Войти через ChatGPT*. Программа покажет код и откроет
     `auth.openai.com/codex/device`; введите код и разрешите доступ. API-ключ не нужен, используются лимиты
     ChatGPT Plus/Pro/Business. Вход в приложении или CLI Codex не нарушается (Dictator получает свой сеанс).
   - Другие провайдеры: введите API-ключ (он хранится зашифрованным через DPAPI).
2. **Главная** → *Запустить*. Когда агент будет готов, можно писать на странице **Чат**.
3. На странице **Telegram** подключите аккаунт (api_id/api_hash с my.telegram.org, номер телефона и код вы вводите
   сами).
4. По желанию сохраните токен от @BotFather на странице **Telegram-бот** и включите бота. Нажмите **Получить код привязки** и отправьте `/pair <код>` в личном чате с ботом.

## Режимы работы

| | Native (по умолчанию) | Docker |
|---|---|---|
| Где работает агент | В Windows, `%LOCALAPPDATA%\Dictator\hermes` | В контейнере `dictator-agent` |
| Управление компьютером | Полное: терминал, файлы, программы + UI Automation | Только через инструменты Dictator (UI Automation, PowerShell — по запросу) |
| Ключ модели | Добавляется прокси, но агент работает под тем же пользователем, что и вы | Никогда не попадает в контейнер |
| Прямой доступ агента к сети | Через сеть Windows | Можно отключить для контейнера (`--network none`) |

В обоих режимах каждый запрос агента к модели проходит через прокси Dictator (с новым токеном при каждом запуске).
Если сеанс, читавший сообщения посторонних, хочет выполнить рискованное действие, сначала спрашивают вас (injection
guard). Для действий в Telegram действуют правила Разрешить / Спросить / Никогда.

## Командная строка

```powershell
agent-harness status | start | stop | restart | reset | journal
agent-harness ask local-1 "привет"
agent-harness config show
dictator doctor          # шаги настройки (в том числе для других AI-агентов)
dictator mcp             # MCP-сервер для Claude Code / Claude Desktop: claude mcp add dictator -- dictator mcp
```

## Отличия от версии для macOS

- В Telegram Desktop нет встроенного чата «AI Assistant». Его заменяют окно чата программы и Telegram-бот. Действия
  агента в Telegram выполняет в вашем аккаунте Telethon.
- Виджеты Loom и дополнения, меняющие экраны Telegram, есть только в Telegram for macOS. В Windows агент отвечает
  текстом, таблицами, изображениями или файлами.
- Вместо AppleScript используются скрипты PowerShell/COM и UI Automation.

## Для разработчиков

[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — структура; `docs/study/` — подробный разбор исходного проекта.

```powershell
uv sync --extra all --extra dev          # с видеокартой NVIDIA также: --extra cuda
uv run ruff check src tests scripts
uv run pytest -q
powershell -ExecutionPolicy Bypass -File install.ps1   # установка из исходников (с ярлыком в меню «Пуск»)
```

Smoke-тесты (без API-ключа, с фиктивной моделью): `scripts/smoke_native.py`, `scripts/smoke_docker.py`.

### Релиз (установщик для Windows)

```powershell
winget install JRSoftware.InnoSetup                          # один раз
powershell -ExecutionPolicy Bypass -File installer\build.ps1   # -> dist\Dictator-Setup-<версия>.exe
```

На GitHub: повысьте версию в `pyproject.toml` (и допишите `CHANGELOG.md`), затем
`git tag v<версия> && git push origin v<версия>`. [Release workflow](.github/workflows/release.yml) прогоняет
тесты, собирает Setup.exe, устанавливает и удаляет его на чистой Windows и публикует в GitHub Release
`Dictator-Setup-<версия>.exe` и `SHA256SUMS.txt`. Цифровая подпись необязательна: запишите полную команду
`signtool sign ... $f` в секрет репозитория `SIGNTOOL`.

Устройство установщика: [installer/dictator.iss](installer/dictator.iss) (страницы и шаги),
[src/dictator/cli/installer.py](src/dictator/cli/installer.py) (шаги от имени пользователя: настройки, Whisper,
Hermes, глубокая память, Ollama), [installer/lang/](installer/lang) (тексты на узбекском, английском и русском).

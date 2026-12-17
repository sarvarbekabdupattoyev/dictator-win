[English](README.md) | **O'zbekcha** | [Русский](README.ru.md)

# Dictator for Windows

![Windows, Telegram va Deep Memory bilan ishlaydigan Dictator AI agenti](site/assets/og.png)

Dictator — Windows uchun bepul va ochiq kodli AI agent. Unga ish stoli dasturlari, Chrome va fayllar bilan ishlash, Telegram chatini qisqacha bayon qilish yoki topshiriqni jadval bo‘yicha bajarishni ayting. [Hermes Agent](https://github.com/NousResearch/hermes-agent) kompyuteringizda yoki izolyatsiyalangan Docker muhitida ishlaydi. Topshiriqlarni dasturdagi chat yoki o‘z Telegram botingizdan yuborasiz.

[Windows uchun yuklab olish](../../releases/latest) · [O‘zbekcha sayt](https://diktator.uz/uz/) · [AI agentlar uchun ma’lumot](site/llms.txt) · [Maxfiylik](PRIVACY.md)

## Dictator nimalar qila oladi?

- **Windows va Chrome boshqaruvi.** Fayllar bilan ishlaydi, UI Automation orqali dasturlarda amallar bajaradi, Chrome’da internetdan ma’lumot qidiradi, Outlook taqvimi va eslatmalar bilan ishlaydi.
- **Ilovalarda tez ishlash.** Agent butun vazifani bitta chaqiruvda bajaradi (12 tagacha qadam, birinchi xatoda to‘xtaydi), tugmani nomi bo‘yicha topadi va nima o‘zgarganini amal javobining o‘zidan o‘qiydi — modelga ancha kam murojaat qiladi. Rust’da yozilgan ixtiyoriy tezkor dvigatel diktovka qisqartmasi, mikrofon va UI Automation ishini bajaradi.
- **Docker izolyatsiyasi.** Hermes Docker Desktop orqali alohida ish maydoni va sozlanadigan tarmoq ruxsatiga ega Debian konteynerida ishlaydi. Mahalliy rejimda agent Windows foydalanuvchisi huquqlaridan foydalanadi.
- **Telegram akkaunti va bot.** Ulangan akkauntning ruxsat etilgan chatlaridan xabarlarni qidiradi, xulosa qiladi va javob beradi. Kompyuter ishlab turganda shaxsiy botingizdan topshiriq yuborishingiz mumkin.
- **Deep Memory va interaktiv graf.** Funksiya yoqilganda Hindsight va PostgreSQL ajratilgan faktlar va xotira grafini shu kompyuterda saqlaydi. Bulut modelini tanlasangiz, faktlarni ajratish uchun suhbat parchalari provayderga yuborilishi mumkin.
- **Fonda bajariladigan vazifalar.** Taymerlar, takrorlanuvchi topshiriqlar va tanlangan Telegram chatlarini kuzatish mavjud. Agent amallari faollik jurnalida ko‘rinadi.
- **Modellar va kengaytmalar.** Bulutdagi yoki mahalliy modelni tanlang, MCP vositalarini ulang va mahalliy rejimda tekshiruvdan o‘tgan skill paketlaridan kerakli qismlarni yoqing. Mahalliy Whisper diktovkasi ham mavjud.

Loyiha [Telegram’ning macOS uchun Dictator dasturi](https://github.com/TelegramMessenger/Dictator) asosida Windows uchun mustaqil ishlab chiqilgan.
Fikr va takliflar uchun [GitHub Issues](../../issues), [email](mailto:abdupattoyevsarvar@gmail.com) yoki [Telegram](https://t.me/sarvarbekabdupattoyev) orqali yozing.

## O'rnatish

[**Releases**](../../releases/latest) sahifasidan `Dictator-Setup-<versiya>.exe` ni yuklab oling va ishga tushiring
(Windows 10 1809+ yoki Windows 11, 64-bit). Setup.exe kichik (~6 MB); kerakli hamma narsani o'zi yuklaydi.
O'rnatuvchi o'zbek, ingliz va rus tillarida ishlaydi.

O'rnatuvchi ketma-ketligi:

1. **Ruxsat** — "barcha foydalanuvchilar uchun" (UAC, tavsiya) yoki "faqat men uchun".
2. **Ruxsatlar** — mikrofon (diktovka), Windows bilan birga ochilish, agent ishlayotganda kompyuter uxlamasligi,
   agent kompyuterni qanday boshqarishi: to'liq boshqaruv (native) yoki izolyatsiya (Docker).
3. **AI model** — ChatGPT obunasi, Claude, OpenAI, OpenRouter, Grok, Ollama Cloud, lokal Ollama (model tanlanadi),
   LM Studio yoki "keyinroq".
4. **Nutq modeli** — Whisper (NVIDIA GPU bo'lsa avtomatik `large-v3-turbo`, aks holda `small`).
5. **Kerakli qismlar** — Hermes agenti, NVIDIA GPU tezlashtirish (GPU bo'lsa), shu kompyuterdagi chuqur xotira,
   Docker Desktop (izolyatsiya rejimida), `dictator` buyruqlari PATH'ga, ish stoli yorlig'i.

Keyin o'rnatuvchi hech narsa so'ramay o'zi yuklab oladi va tekshiradi:

| Nima | Qayerdan | Tekshiruv |
|---|---|---|
| uv 0.13.5 | github.com/astral-sh/uv | SHA-256 qat'iy |
| Python 3.12.15 | github.com/astral-sh/python-build-standalone | SHA-256 qat'iy |
| Python kutubxonalari | PyPI | `uv.lock` dagi xeshlar |
| Visual C++ runtime (yo'q yoki 14.40 dan eski bo'lsa) | Microsoft (aka.ms) | Authenticode imzosi (Microsoft) |
| Hermes Agent | github.com/NousResearch/hermes-agent | rasmiy o'rnatuvchi, qat'iy commit |
| Whisper modeli | huggingface.co (Systran / mobiuslabs) | — |
| Chuqur xotira (Hindsight + PostgreSQL) | PyPI (`hindsight-api-slim` 1.1.0) | qat'iy versiya |
| Ollama + model (tanlansa) | github.com/ollama/ollama, ollama.com | SHA-256 qat'iy |
| Docker Desktop (tanlansa) | winget | winget manifest xeshi |

Internet tezligiga qarab 5–20 daqiqa davom etadi. Python yoki kutubxonalarni o'rnatib bo'lmasa, o'rnatuvchi hech
narsani ko'chirmasdan to'xtaydi — ishga tushmaydigan Dictator qolmaydi.

Dastur `C:\Program Files\Dictator` ga, ma'lumotlaringiz `%LOCALAPPDATA%\Dictator` ga o'rnatiladi. Mavjud Dictator
ustidan o'rnatilganda sozlamalaringiz (provayder, til, rejim) saqlanadi, faqat yetishmaganlari to'ldiriladi.
O'chirishda (Sozlamalar → Ilovalar) ma'lumotlarni ham o'chirish-o'chirmaslik so'raladi.

**SmartScreen:** o'rnatuvchi hali kod imzosiga ega emas, shuning uchun Windows "Windows protected your PC" deyishi
mumkin — *More info → Run anyway* ni tanlang. Faylni relizdagi `SHA256SUMS.txt` bilan solishtirishingiz mumkin:

```powershell
Get-FileHash .\Dictator-Setup-*.exe -Algorithm SHA256
```

Jim o'rnatish (IT uchun): `Dictator-Setup-<versiya>.exe /VERYSILENT /PROVIDER=chatgpt /WHISPER=auto /MODE=native` —
barcha parametrlar [installer/dictator.iss](installer/dictator.iss) boshida.

Birinchi ochilishda Dictator sozlash qo'llanmasini ko'rsatadi:
1. **Model** sahifasida provayderni tanlang:
   - **ChatGPT obunasi (Codex orqali kirish)**: *ChatGPT bilan kirish* tugmasini bosing. Dastur kod ko'rsatadi va
     `auth.openai.com/codex/device` sahifasini ochadi; kodni kiritib, ruxsat bering. API kalit kerak emas,
     ChatGPT Plus/Pro/Business limitidan foydalaniladi. Codex ilovangiz yoki CLI'dagi kirish buzilmaydi
     (Dictator alohida sessiya oladi).
   - Boshqa provayderlar: API kalitni kiriting (kalit DPAPI bilan shifrlanib saqlanadi).
2. **Bosh sahifa** → *Ishga tushirish*. Agent tayyor bo'lgach, **Chat** sahifasida yozishingiz mumkin.
3. **Telegram** sahifasida akkauntingizni ulang (my.telegram.org'dan api_id/api_hash, telefon va kodni o'zingiz
   kiritasiz).
4. Ixtiyoriy. **Telegram bot** sahifasida @BotFather bergan tokenni saqlang va botni yoqing. **Ulash kodini olish** tugmasini bosing va botning shaxsiy chatiga `/pair <kod>` yuboring.

## Ishlash rejimlari

| | Native (sukut bo'yicha) | Docker |
|---|---|---|
| Agent qayerda | Windows'da, `%LOCALAPPDATA%\Dictator\hermes` | `dictator-agent` konteynerida |
| Kompyuterni boshqarish | To'liq: terminal, fayllar, dasturlar + UI Automation | Faqat Dictator vositalari orqali (UI Automation, PowerShell — so'rov bilan) |
| Model kaliti | Proksida qo'shiladi, lekin agent siz bilan bir foydalanuvchi | Konteynerga hech qachon kirmaydi |
| Agentning tarmoqqa bevosita kirishi | Windows tarmog‘i orqali | Konteyner uchun o‘chirib qo‘yish mumkin (`--network none`) |

Ikkala rejimda ham agentning har bir model so'rovi Dictator proksisi orqali o'tadi (har ishga tushishda yangi token).
So‘rovlar kompyuterda bajarilishi uchun mahalliy modelni tanlang. Konteyner tarmog‘i o‘chirilganda ham Windows’dagi proksi sozlangan bulut modeliga murojaat qila oladi.
Begonalarning xabarlarini o'qigan sessiya xavfli amal bajarmoqchi bo'lsa, sizdan so'raladi (injection guard).
Telegram amallari uchun Allow/Ask/Never qoidalari amal qiladi.

## Buyruq qatori

```powershell
agent-harness status | start | stop | restart | reset | journal
agent-harness ask local-1 "salom"
agent-harness config show
dictator doctor          # sozlash bosqichlari (boshqa AI agentlar uchun ham)
dictator mcp             # Claude Code / Claude Desktop uchun MCP server: claude mcp add dictator -- dictator mcp
```

## macOS versiyasidan farqlar

- Telegram Desktop'da ichki "AI Assistant" chati yo'q. Uning o'rnida dastur oynasidagi chat va Telegram bot
  ishlatiladi. Agentning Telegram amallarini akkauntingizda Telethon bajaradi.
- Loom vidjetlari va Telegram ekranlarini o'zgartiruvchi add-on'lar faqat Telegram for macOS'da mavjud. Windows'da
  agent javobni matn, jadval, rasm yoki fayl ko'rinishida beradi.
- AppleScript'lar o'rnini PowerShell/COM skriptlari va UI Automation egalladi.

## Ishlab chiquvchilar uchun

[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — tuzilma; `docs/study/` — asl loyihaning batafsil tahlili.

```powershell
uv sync --extra all --extra dev          # NVIDIA GPU bo'lsa: --extra cuda ham
uv run ruff check src tests scripts
uv run pytest -q
powershell -ExecutionPolicy Bypass -File install.ps1   # manba koddan o'rnatish (Start menyusi yorlig'i bilan)
```

Smoke testlar (API kalitisiz, soxta model bilan): `scripts/smoke_native.py`, `scripts/smoke_docker.py`.

### Reliz (Windows o'rnatuvchisi)

```powershell
winget install JRSoftware.InnoSetup                          # bir marta
powershell -ExecutionPolicy Bypass -File installer\build.ps1   # -> dist\Dictator-Setup-<versiya>.exe
```

GitHub'da: `pyproject.toml` dagi versiyani oshiring (va `CHANGELOG.md` ga yozing), so'ng
`git tag v<versiya> && git push origin v<versiya>`. [Release workflow](.github/workflows/release.yml) testlarni
o'tkazadi, Setup.exe'ni yig'adi, uni toza Windows'da o'rnatib-o'chirib sinaydi va GitHub Release'ga
`Dictator-Setup-<versiya>.exe` hamda `SHA256SUMS.txt` ni joylaydi. Kod imzosi ixtiyoriy: `SIGNTOOL` repository
secret'iga to'liq `signtool sign ... $f` buyrug'ini yozing.

O'rnatuvchi tuzilmasi: [installer/dictator.iss](installer/dictator.iss) (sahifalar va bosqichlar),
[src/dictator/cli/installer.py](src/dictator/cli/installer.py) (foydalanuvchi nomidan bajariladigan qadamlar:
sozlamalar, Whisper, Hermes, chuqur xotira, Ollama), [installer/lang/](installer/lang) (o'zbek, ingliz, rus
matnlari).

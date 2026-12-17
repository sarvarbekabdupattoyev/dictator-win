"""User-facing strings of the Windows control area: Uzbek (default), English, Russian.

Only what a person reads goes through here (approval titles, script names in the settings list, the
keep-awake reason, the startup hint). Messages returned to the model stay English, as upstream.
"""
from __future__ import annotations

import ctypes
import sys
from collections.abc import Callable

LANGUAGES = ("uz", "en", "ru")

_STRINGS: dict[str, dict[str, str]] = {
    # Fixed scripts (settings rows and approval titles)
    "script.show_notification": {
        "uz": "Bildirishnoma ko‘rsatish", "en": "Show a notification", "ru": "Показать уведомление"},
    "script.set_volume": {
        "uz": "Ovoz balandligini o‘rnatish", "en": "Set the output volume", "ru": "Изменить громкость"},
    "script.add_reminder": {
        "uz": "Eslatma qo‘shish", "en": "Add a reminder", "ru": "Добавить напоминание"},
    "script.create_note": {
        "uz": "Qayd yaratish", "en": "Create a note", "ru": "Создать заметку"},
    "script.today_events": {
        "uz": "Bugungi taqvimni o‘qish", "en": "Read today's calendar", "ru": "Прочитать календарь на сегодня"},
    "script.open_link": {
        "uz": "Havolani ochish", "en": "Open a link", "ru": "Открыть ссылку"},
    "script.run_powershell": {
        "uz": "PowerShell skriptini ishga tushirish", "en": "Run a PowerShell script",
        "ru": "Запустить скрипт PowerShell"},
    # Esc twice / the user taking the PC back (interrupt.py), shown as Windows notifications
    "interrupt.stopped.title": {
        "uz": "Agent to‘xtatildi", "en": "The agent was stopped", "ru": "Агент остановлен"},
    "interrupt.stopped.text": {
        "uz": "Esc tugmasini ikki marta bosdingiz: agentning kompyuterdagi ishi to‘xtatildi.",
        "en": "You pressed Esc twice: the agent's work on the PC was stopped.",
        "ru": "Вы дважды нажали Esc: работа агента на компьютере остановлена."},
    "interrupt.paused.title": {
        "uz": "Agent pauzada", "en": "The agent paused", "ru": "Агент на паузе"},
    "interrupt.paused.text": {
        "uz": "Sichqoncha yoki klaviaturadan foydalandingiz, agent kompyuterda ishlashni to‘xtatdi. Davom ettirish "
              "uchun chatga yozing.",
        "en": "You used the mouse or keyboard, so the agent stopped acting on the PC. Write in the chat to let it "
              "go on.",
        "ru": "Вы воспользовались мышью или клавиатурой, и агент перестал действовать на компьютере. Напишите в "
              "чат, чтобы он продолжил."},
    # Instant commands (instant.py): replies sent without the model
    "instant.done": {
        "uz": '✓ {what} — {app}', "en": '✓ {what} — {app}', "ru": '✓ {what} — {app}'},
    "instant.failed": {
        "uz": 'Bajarilmadi: {reason}', "en": 'Not done: {reason}', "ru": 'Не выполнено: {reason}'},
    "instant.no_window": {
        "uz": 'Buyruq beriladigan oyna yo‘q: Dictator’dan boshqa ochiq oyna topilmadi.', "en": "There is no window to act on: no open window other than Dictator's.", "ru": 'Нет окна для команды: кроме Dictator, открытых окон нет.'},
    "instant.page_down": {
        "uz": 'Pastga aylantirildi', "en": 'Scrolled down', "ru": 'Прокручено вниз'},
    "instant.page_up": {
        "uz": 'Yuqoriga aylantirildi', "en": 'Scrolled up', "ru": 'Прокручено вверх'},
    "instant.top": {
        "uz": 'Boshiga o‘tildi', "en": 'Went to the top', "ru": 'Перешли в начало'},
    "instant.bottom": {
        "uz": 'Oxiriga o‘tildi', "en": 'Went to the bottom', "ru": 'Перешли в конец'},
    "instant.next_tab": {
        "uz": 'Keyingi tab', "en": 'Next tab', "ru": 'Следующая вкладка'},
    "instant.prev_tab": {
        "uz": 'Oldingi tab', "en": 'Previous tab', "ru": 'Предыдущая вкладка'},
    "instant.new_tab": {
        "uz": 'Yangi tab ochildi', "en": 'New tab opened', "ru": 'Открыта новая вкладка'},
    "instant.close_tab": {
        "uz": 'Tab yopildi', "en": 'Tab closed', "ru": 'Вкладка закрыта'},
    "instant.reopen_tab": {
        "uz": 'Yopilgan tab qayta ochildi', "en": 'Closed tab reopened', "ru": 'Закрытая вкладка открыта снова'},
    "instant.zoom_in": {
        "uz": 'Yaqinlashtirildi', "en": 'Zoomed in', "ru": 'Масштаб увеличен'},
    "instant.zoom_out": {
        "uz": 'Uzoqlashtirildi', "en": 'Zoomed out', "ru": 'Масштаб уменьшен'},
    "instant.zoom_reset": {
        "uz": 'Masshtab tiklandi', "en": 'Zoom reset', "ru": 'Масштаб сброшен'},
    "instant.back": {
        "uz": 'Orqaga qaytildi', "en": 'Went back', "ru": 'Назад'},
    "instant.forward": {
        "uz": 'Oldinga o‘tildi', "en": 'Went forward', "ru": 'Вперёд'},
    "instant.refresh": {
        "uz": 'Yangilandi', "en": 'Refreshed', "ru": 'Обновлено'},
    "instant.minimize": {
        "uz": 'Oyna yig‘ildi', "en": 'Window minimized', "ru": 'Окно свёрнуто'},
    "instant.maximize": {
        "uz": 'Oyna kattalashtirildi', "en": 'Window maximized', "ru": 'Окно развёрнуто'},
    "instant.press": {
        "uz": '{chord} bosildi', "en": 'Pressed {chord}', "ru": 'Нажато {chord}'},
    "instant.launch": {
        "uz": '✓ {app} ishga tushirildi', "en": '✓ {app} started', "ru": '✓ {app} запущено'},
    # Script descriptions shown above the values in an approval
    "desc.show_notification": {
        "uz": "Windows bildirishnomasini ko‘rsatadi.", "en": "Shows a Windows notification.",
        "ru": "Показывает уведомление Windows."},
    "desc.set_volume": {
        "uz": "Kompyuter ovozini o‘zgartiradi.", "en": "Changes the PC's output volume.",
        "ru": "Меняет громкость компьютера."},
    "desc.add_reminder": {
        "uz": "Eslatma qo‘shadi (Outlook vazifasi yoki belgilangan vaqtdagi bildirishnoma).",
        "en": "Adds a reminder (an Outlook task, or a notification at the given time).",
        "ru": "Добавляет напоминание (задача Outlook или уведомление в заданное время)."},
    "desc.create_note": {
        "uz": "Hujjatlar\\Dictator Notes papkasida qayd yaratadi.",
        "en": "Creates a note in Documents\\Dictator Notes.",
        "ru": "Создаёт заметку в папке Документы\\Dictator Notes."},
    "desc.today_events": {
        "uz": "Outlook taqvimidan bugungi uchrashuvlarni o‘qiydi.",
        "en": "Reads today's events from the Outlook calendar.",
        "ru": "Читает сегодняшние события из календаря Outlook."},
    "desc.open_link": {
        "uz": "https havolani standart brauzerda ochadi.", "en": "Opens an https link in the default browser.",
        "ru": "Открывает https-ссылку в браузере по умолчанию."},
    "desc.run_powershell": {
        "uz": "Agent yozgan skript sizning nomingizdan (administrator huquqisiz) ishlaydi:",
        "en": "The agent wrote this script; it runs as you, without administrator rights:",
        "ru": "Этот скрипт написал агент; он запустится от вашего имени без прав администратора:"},
    "timeout": {"uz": "Vaqt chegarasi", "en": "Time limit", "ru": "Лимит времени"},
    # Desktop control
    "desktop.use_app": {
        "uz": "{app} ilovasini ko‘rish va boshqarish", "en": "See and use {app}",
        "ru": "Видеть и использовать {app}"},
    "desktop.use_app.text": {
        "uz": "Agent {app} oynalarini o‘qiydi, bosadi va matn yozadi (ilova yopilguncha). Birinchi amal:",
        "en": "The agent reads, clicks and types in {app} windows until the app closes. First action:",
        "ru": "Агент читает окна {app}, нажимает и печатает в них, пока приложение открыто. Первое действие:"},
    "automation.control": {
        "uz": "Dictator {app} ilovasini boshqarmoqchi", "en": "Dictator wants to control {app}",
        "ru": "Dictator хочет управлять {app}"},
    # Files and MCP
    "file.give": {
        "uz": "Agentga kompyuteringizdagi faylni berish", "en": "Give the agent a file from your PC",
        "ru": "Передать агенту файл с компьютера"},
    "mcp.add": {
        "uz": "Windows MCP serverini qo‘shish: {name}", "en": "Add a Windows MCP server: {name}",
        "ru": "Добавить MCP-сервер Windows: {name}"},
    "mcp.loosen": {
        "uz": "{name}: {tool} uchun qoidani yumshatish ({rule})", "en": "Loosen the rule for {name}: {tool} ({rule})",
        "ru": "Ослабить правило для {name}: {tool} ({rule})"},
    # App helpers
    "keepawake.reason": {
        "uz": "Dictator: agent bilan aloqani saqlab turibdi", "en": "Dictator: keeping the agent reachable",
        "ru": "Dictator: агент остаётся на связи"},
    "login.disabled": {
        "uz": "Dictator’ga Sozlamalar › Ilovalar › Ishga tushirish bo‘limida ruxsat bering",
        "en": "Allow Dictator in Settings › Apps › Startup",
        "ru": "Разрешите Dictator в Параметры › Приложения › Автозагрузка"},
    "reminder.toast_title": {"uz": "Eslatma", "en": "Reminder", "ru": "Напоминание"},
    "rule.allow": {"uz": "Ruxsat", "en": "Allow", "ru": "Разрешить"},
    "rule.confirm": {"uz": "So‘rash", "en": "Ask", "ru": "Спрашивать"},
    "rule.deny": {"uz": "Hech qachon", "en": "Never", "ru": "Никогда"},
}


def system_language() -> str:
    """uz/en/ru from the Windows UI language; anything else -> uz (the product default)."""
    if sys.platform == "win32":
        try:
            lang_id = ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF
            return {0x09: "en", 0x19: "ru", 0x43: "uz"}.get(lang_id, "uz")
        except Exception:  # noqa: BLE001, S110
            pass
    return "uz"


_language_source: Callable[[], str] = lambda: ""


def set_language_source(fn: Callable[[], str]) -> None:
    """The harness config's `language` ("" = follow Windows)."""
    global _language_source
    _language_source = fn


def current_language() -> str:
    try:
        lang = _language_source() or ""
    except Exception:  # noqa: BLE001
        lang = ""
    return lang if lang in LANGUAGES else system_language()


def tr(key: str, lang: str | None = None, **kwargs: object) -> str:
    entry = _STRINGS.get(key)
    if entry is None:
        return key
    text = entry.get(lang or current_language()) or entry["uz"]
    return text.format(**kwargs) if kwargs else text

"""Tiny dictionary-based i18n (English base, Russian translation), no Qt needed.

Same approach as the qgis-command-line plugin: no .ts/.qm toolchain for the alpha.
The language is taken from the settings ("auto" = QGIS locale inside QGIS,
otherwise the system UI language).
"""

import locale
import os
import sys

_LANG = None


def set_language(code):
    global _LANG
    _LANG = (code or "en")[:2].lower()


def language():
    global _LANG
    if _LANG is None:
        _LANG = _detect()
    return _LANG


def _detect():
    env = os.environ.get("QGS_RESOLVER_LANG")
    if env:
        return env[:2].lower()
    if "qgis.core" in sys.modules:
        try:
            from qgis.core import QgsSettings
            value = QgsSettings().value("locale/userLocale", "") or ""
            if value:
                return str(value)[:2].lower()
        except Exception:  # noqa: BLE001 - any failure falls back to the system
            pass
    if sys.platform == "win32":
        try:
            import ctypes
            lang_id = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            return {0x19: "ru"}.get(lang_id & 0x3FF, "en")
        except Exception:  # noqa: BLE001
            pass
    try:
        code = locale.getlocale()[0] or ""
    except ValueError:
        code = ""
    return (code or os.environ.get("LANG", "en"))[:2].lower()


def tr(text):
    if language() == "ru":
        return _RU.get(text, text)
    return text


_RU = {
    # entities / groups
    "Layers": "Слои",
    "Map themes": "Темы карты",
    "Layouts": "Макеты",
    "Project": "Проект",
    "Project file (save date, author, QGIS version)": "Файл проекта (дата сохранения, автор, версия QGIS)",
    "Project properties": "Свойства проекта",
    "Layer tree": "Дерево слоёв",
    "Map view (extent)": "Вид карты (экстент)",
    "Project CRS": "СК проекта",
    "Project vertical CRS": "Вертикальная СК проекта",
    "Project title": "Заголовок проекта",
    "Project home": "Домашний каталог проекта",
    "Project metadata": "Метаданные проекта",
    "Relations": "Связи",
    "Snapping": "Прилипание",
    "Spatial bookmarks": "Пространственные закладки",
    "Annotations": "Аннотации",
    "Datum transformations": "Преобразования датумов",
    "View settings (scales, default extent)": "Настройки вида (масштабы, экстент по умолчанию)",
    "Style settings": "Настройки стилей",
    "Temporal settings": "Настройки времени",
    "Display settings": "Настройки отображения",
    "GPS settings": "Настройки GPS",
    "Elevation": "Высоты",
    "Labeling": "Подписи",
    "Server properties": "Свойства сервера",
    # change descriptions
    "attribute {0}": "атрибут {0}",
    "text": "текст",
    "order of {0}": "порядок: {0}",
    "added": "добавлено",
    "removed": "удалено",
    "changed": "изменено",
    "absent": "нет",
    "whole element": "элемент целиком",
    "Layer «{0}» is referenced but no longer exists: reference removed ({1})":
        "Слой «{0}» упоминается, но больше не существует: ссылка удалена ({1})",
    "Layer «{0}» had no place in the layer tree: added to the root":
        "Слою «{0}» не нашлось места в дереве слоёв: добавлен в корень",
    "Layer «{0}» was moved on both sides: kept in «{1}»":
        "Слой «{0}» перемещён с обеих сторон: оставлен в «{1}»",
    "(root)": "(корень)",
    # CLI
    "Merged {0} without conflicts.": "{0}: слияние без конфликтов.",
    "{0}: {1} conflict(s) need a decision.": "{0}: требуется решение по {1} конфликт(ам).",
    "Cannot read {0}: {1}": "Не удалось прочитать {0}: {1}",
    "Last commit": "Последний коммит",
    "No differences: the project on disk is the same as in the last commit.":
        "Различий нет: проект на диске совпадает с последним коммитом.",
    "No differences: both versions of the project are the same.": "Различий нет: обе версии проекта одинаковы.",
    "Nothing to merge: both versions of the project are the same.": "Объединять нечего: обе версии проекта одинаковы.",
    "Line endings, formatting, attribute order and the save date and author are not counted.":
        "Концы строк, форматирование, порядок атрибутов, дата и автор сохранения не учитываются.",
    "On disk": "На диске",
    "QGIS project": "Проект QGIS",
    "QGIS projects (*.qgs *.qgz)": "Проекты QGIS (*.qgs *.qgz)",
    "Left": "Слева",
    "Right": "Справа",
    "One side is empty (file added or deleted): nothing to compare.":
        "Одна из сторон пуста (файл добавлен или удалён): сравнивать нечего.",
    "QGS Resolver — {0}": "QGS Resolver — {0}",
    "{0} has no git conflict.": "У {0} нет конфликта git.",
    "{0} is not committed in a git repository.": "{0} не закоммичен в репозитории git.",
    "This version of the project is not valid XML. Fix it here (the file itself is not changed) or cancel.":
        "Эта версия проекта — некорректный XML. Исправьте её здесь (сам файл не меняется) или отмените.",
    "Cannot read {0}": "Не удалось прочитать {0}",
    # plugin
    "Resolve a project conflict…": "Разрешить конфликт проекта…",
    "QGS Resolver: merge the versions of a QGIS project kept in git":
        "QGS Resolver: слияние версий проекта QGIS, хранящегося в git",
    "Compare the project with its last commit…": "Сравнить проект с последним коммитом…",
    "Settings and Git integration…": "Настройки и интеграция с Git…",
    "The open project was merged on disk. Reload it now?": "Открытый проект слит на диске. Перезагрузить его?",
    "This project has an unresolved git conflict: you are looking at your version only.":
        "У проекта неразрешённый конфликт git: сейчас открыта только ваша версия.",
    "Resolve…": "Разрешить…",
    "Conflict resolved and marked as resolved in git.": "Конфликт разрешён и отмечен в git как разрешённый.",
    "Unsaved changes are not compared: save the project first to include them.":
        "Несохранённые изменения не сравниваются: сначала сохраните проект.",
    # main window
    "Mine": "Мой",
    "Cloud": "Облако",
    "Settings…": "Настройки…",
    "Filter…": "Фильтр…",
    "All changes": "Все изменения",
    "Conflicts": "Конфликты",
    "To decide": "Нужно решить",
    "Changed on this side. Check to take the whole item from it.":
        "Изменено на этой стороне. Отметьте, чтобы взять элемент целиком отсюда.",
    "Show base": "Показать базовую версию",
    "Result": "Результат",
    "Result XML": "XML результата",
    "Keep mine in every conflict": "Оставить моё во всех конфликтах",
    "Take the cloud in every conflict": "Взять облако во всех конфликтах",
    "Forget my choices": "Сбросить мои решения",
    "Previous conflict to decide": "Предыдущий нерешённый конфликт",
    "Next conflict to decide": "Следующий нерешённый конфликт",
    "Edit the XML of the selected element…": "Править XML выбранного элемента…",
    "Show / edit the whole result XML…": "Показать / править весь XML результата…",
    "Changed": "Изменено",
    "● changed on that side   ○ kept by your settings   ⚠ to decide   ✔ decided":
        "● изменено на этой стороне   ○ оставлено по настройкам   ⚠ нужно решить   ✔ решено",
    "● changed": "● изменено",
    "Change": "Изменение",
    "Base": "База",
    "Next time, do not show this window when nothing needs a decision":
        "В следующий раз не показывать окно, если решать нечего",
    "Save the result": "Сохранить результат",
    "Replaced by XML edited by hand": "Заменено XML, отредактированным вручную",
    "Rebase in progress: your commits are replayed on top of the cloud; «Mine» is your commit, «Cloud» is the "
    "upstream branch.": "Идёт rebase: ваши коммиты накладываются поверх облака; «Мой» — ваш коммит, «Облако» — "
                        "вышестоящая ветка.",
    "No common version: every difference is shown as a conflict.":
        "Нет общей версии: каждое различие показано как конфликт.",
    "Select a change of a layer, theme, layout or section first.":
        "Сначала выберите изменение слоя, темы, макета или раздела.",
    "This element as it is in the result now. Your text replaces it in the result; the other changes are still "
    "merged.": "Элемент в том виде, в каком он сейчас в результате. Ваш текст заменит его; остальные изменения "
               "по-прежнему сливаются.",
    "The whole merged project. Edit it only for what the window cannot do: the edited text is saved as is.":
        "Весь слитый проект. Правьте его только для того, что нельзя сделать в окне: текст сохраняется как есть.",
    "QGS Resolver — compare projects": "QGS Resolver — сравнение проектов",
    "QGS Resolver — merge projects": "QGS Resolver — слияние проектов",
    "Take the whole item from this side": "Взять элемент целиком с этой стороны",
    "{0} item(s) differ, {1} change(s).": "Различаются элементов: {0}, изменений: {1}.",
    "Undecided conflicts keep your version.": "В нерешённых конфликтах остаётся ваша версия.",
    "The result XML was edited by hand: choices made now are not applied to it.":
        "XML результата отредактирован вручную: новые решения к нему не применяются.",
    "Nothing left to decide.": "Решать больше нечего.",
    "unchanged": "без изменений",
    "Kept by your extent / visibility settings": "Оставлено по вашим настройкам экстента / видимости",
    "Edit XML: {0}": "Правка XML: {0}",
    "{0} change(s) merged automatically": "автоматически слито изменений: {0}",
    "Decided by your settings": "Решено по вашим настройкам",
    "absent on this side": "на этой стороне отсутствует",
    "{0} conflict(s) are not decided: your version will be kept for them. Save anyway?":
        "Не решено конфликтов: {0}. Для них останется ваша версия. Всё равно сохранить?",
    "{0} kept by your extent / visibility settings": "оставлено по настройкам экстента / видимости: {0}",
    "{0} conflict(s), {1} to decide": "конфликтов: {0}, нужно решить: {1}",
    "{0} reference(s) repaired": "исправлено ссылок: {0}",
    # settings
    "QGS Resolver — settings": "QGS Resolver — настройки",
    "When both sides changed it": "Если изменили обе стороны",
    "Map extent:": "Экстент карты:",
    "Layer visibility and expanded groups:": "Видимость слоёв и раскрытые группы:",
    "Any other conflict:": "Любой другой конфликт:",
    "Attachments (.qgz data, _attachments.zip):": "Вложения (данные .qgz, _attachments.zip):",
    "Binary files saved with the project: git cannot merge them, so the whole file is taken from one side.":
        "Бинарные файлы, которые QGIS сохраняет вместе с проектом: git не умеет их сливать, поэтому файл целиком "
        "берётся с одной стороны.",
    "{0}: changed on both sides, took «{1}» (attachments setting).":
        "{0}: изменён с обеих сторон, взят «{1}» (настройка вложений).",
    "{0}: took «{1}».": "{0}: взят «{1}».",
    "… the rest is not shown: the element is too large.": "… остальное не показано: элемент слишком большой.",
    "Loading QGIS components…": "Загрузка компонентов QGIS…",
    "Comparing the versions…": "Сравнение версий…",
    "Merging the versions…": "Слияние версий…",
    "Reading «{0}»…": "Чтение версии «{0}»…",
    "Windows opened by git look like QGIS (its interface theme)": "Окна, которые открывает git, оформлены как QGIS (тема интерфейса)",
    "QGIS saves its theme (colours, style, font) each time the plugin starts. Off: the system look. A stylesheet can "
    "also be given with --stylesheet.":
        "QGIS сохраняет свою тему (цвета, стиль, шрифт) при каждом запуске плагина. Если выключено — системное "
        "оформление. Таблицу стилей можно передать и явно: --stylesheet.",
    "{0}: Git LFS could not provide the file: {1}": "{0}: Git LFS не выдал файл: {1}",
    "{0}: Git LFS could not store the result: {1}": "{0}: Git LFS не сохранил результат: {1}",
    "Extent and check boxes are personal view state: with «Keep mine» your map does not jump after a pull. Layers, "
    "styles, themes and layouts are always merged.":
        "Экстент и галочки — личное состояние вида: с «Оставить моё» карта не прыгает после pull. Слои, стили, темы и "
        "макеты сливаются всегда.",
    "Behaviour": "Поведение",
    "Resolve silently when nothing needs a decision": "Разрешать молча, если решать нечего",
    "No contradictions left after applying the settings above: the result is written without showing the window.":
        "Если после применения настроек выше противоречий не осталось, результат записывается без окна.",
    "During git pull / merge, open the window when a decision is needed (otherwise the file is left as a conflict)":
        "При git pull / merge открывать окно, если нужно решение (иначе файл остаётся в конфликте)",
    "Repair references to removed layers after merging": "Исправлять ссылки на удалённые слои после слияния",
    "Git integration": "Интеграция с Git",
    "Install for all my repositories": "Установить для всех моих репозиториев",
    "Install for one repository…": "Установить для одного репозитория…",
    "Also make it the default git mergetool / difftool": "Сделать также mergetool / difftool по умолчанию",
    "Repository folder": "Папка репозитория",
    "Language:": "Язык:",
    "Not installed yet. The merge driver lets git merge *.qgs / *.qgz itself, in any Git client; it also registers "
    "the «qgs» mergetool and difftool.":
        "Пока не установлено. Merge-драйвер позволяет git самому сливать *.qgs / *.qgz в любом Git-клиенте; также "
        "регистрируются mergetool и difftool «qgs».",
    "Keep my extent": "Оставить мой экстент",
    "Take the extent from the cloud": "Взять экстент из облака",
    "Merge normally (ask on conflict)": "Сливать как обычно (спрашивать при конфликте)",
    "Keep my check boxes": "Оставить мои галочки",
    "Take them from the cloud": "Взять из облака",
    "Ask me": "Спрашивать меня",
    "Keep mine": "Оставлять моё",
    "Take the cloud version": "Брать версию из облака",
    "Like QGIS / the system": "Как в QGIS / системе",
    "git was not found in PATH.": "git не найден в PATH.",
    "The merge driver is installed: QGIS projects are merged automatically during pull / merge / rebase.":
        "Merge-драйвер установлен: проекты QGIS сливаются автоматически при pull / merge / rebase.",
    "This folder is not in a git repository.": "Эта папка не находится в репозитории git.",
    # XML editor
    "Check XML": "Проверить XML",
    "Go to the error": "К ошибке",
    "Next conflict marker": "Следующий маркер конфликта",
    "Find… (Enter: next)": "Найти… (Enter — далее)",
    "The XML is well-formed.": "XML корректен.",
    "The text contains git conflict markers (<<<<<<<, =======, >>>>>>>): keep one of the two versions between them "
    "and delete the markers.": "В тексте есть маркеры конфликта git (<<<<<<<, =======, >>>>>>>): оставьте одну из "
                               "двух версий между ними и удалите маркеры.",
    "XML error: {0}": "Ошибка XML: {0}",
    "line {0}, column {1}": "строка {0}, столбец {1}",
}

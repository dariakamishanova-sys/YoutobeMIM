"""Сверка версии LPF и файлов полного выпуска. Ничего не меняет и не публикует."""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from zipfile import BadZipFile, ZipFile

TEMPLATES = Path(__file__).resolve().parent / "templates"
MAX_DOC = 8 * 1024 * 1024


def read_docs(source, names):
    """Читаем только нужные документы из docs/, без распаковки и запуска кода."""
    if source.is_dir():
        for name in names:
            file = source / "docs" / name
            if file.is_file() and file.stat().st_size <= MAX_DOC:
                yield name, file.read_bytes()
        return
    with ZipFile(source) as archive:
        index = {}
        for entry in archive.infolist():
            parts = entry.filename.split("/")
            if len(parts) not in (2, 3) or parts[-2] != "docs" or parts[-1] not in names:
                continue
            if parts[-1] in index:
                raise ValueError("Несколько копий документа " + parts[-1])
            index[parts[-1]] = entry
        for name, entry in index.items():
            if entry.file_size <= MAX_DOC:
                yield name, archive.read(entry)


def check_sources(source):
    snapshot = json.loads((TEMPLATES / "lpf-sources.json").read_text(encoding="utf-8"))
    originals = snapshot["sha256"]
    actual = {name: hashlib.sha256(body.replace(b"\r\n", b"\n")).hexdigest()
              for name, body in read_docs(source, originals)}
    issues = []
    for name, digest in originals.items():
        if name not in actual:
            issues.append("Нет документа или превышен размер 8 МиБ — " + name)
        elif actual[name] != digest:
            issues.append("Изменён документ, перечитайте его — " + name)
    if not issues:
        print(f"LPF • {len(actual)} документов совпадают с копией от {snapshot['date']}.")
    print("Сравнены только учтённые документы. Сверьте применимость и новые правила по источнику.")
    return issues


def check_package(folder):
    from PIL import Image
    issues = []
    if not folder.is_dir():
        raise ValueError("Укажите папку выпуска")

    def read(name):
        path = folder / name
        body = path.read_text(encoding="utf-8-sig").strip() if path.is_file() else ""
        if not body:
            issues.append("Нет файла или файл пуст — " + name)
        return body

    pairs = read("01-названия.txt")
    titles = set()
    for letter in "ABC":
        chunks = re.findall(rf"^{letter}[ \t]+—[ \t]+(.*?)(?=^[ABC][ \t]+—|\Z)", pairs, re.M | re.S)
        block = chunks[0].strip() if len(chunks) == 1 else ""
        title = block.partition("\n")[0].strip()
        if not 1 <= len(title) <= 100 or title.startswith("["):
            issues.append(f"{letter} — нужно одно название от 1 до 100 знаков")
        elif title.casefold() in titles:
            issues.append(f"{letter} — название повторяет другую пару")
        else:
            titles.add(title.casefold())
        for key in ("Обложка", "Текст обложки", "Первые строки"):
            if not re.search(rf"^{key}:[ \t]+[^\s\[]", block, re.M):
                issues.append(f"{letter} — заполните поле «{key}»")
        covers = [p for p in folder.iterdir() if p.is_file()
                  and re.fullmatch(letter + r"(?:[-_ ].+)?\.(?:png|jpe?g)", p.name, re.I)]
        if len(covers) != 1:
            issues.append(f"{letter} — нужна одна обложка JPG или PNG")
            continue
        file = covers[0]
        if not re.search(rf"^Обложка:[ \t]+{re.escape(file.name)}[ \t]*$", block, re.M):
            issues.append(f"{letter} — имя файла отличается от указанного в паре")
        try:
            with Image.open(file) as image:
                expected = "PNG" if file.suffix.lower() == ".png" else "JPEG"
                if image.format != expected or image.size != (1280, 720) or file.stat().st_size >= 2_000_000:
                    issues.append(f"{letter} — проверьте формат, 1280 × 720 и размер менее 2 МБ")
                image.verify()
        except (OSError, SyntaxError, Image.DecompressionBombError):
            issues.append(f"{letter} — не удалось прочесть обложку")

    description = read("02-описание-и-таймкоды.txt")
    marks = re.findall(r"^((?:\d+:)?\d{2}:[0-5]\d)[ \t]+\S", description, re.M)
    seconds = []
    for stamp in marks:
        parts = list(map(int, stamp.split(":")))
        if len(parts) == 3 and parts[1] > 59:
            issues.append("Неверные минуты — " + stamp)
        seconds.append(sum(n * 60**i for i, n in enumerate(reversed(parts))))
    if len(marks) < 3 or marks[0] != "00:00" or any(b - a < 10 for a, b in zip(seconds, seconds[1:])):
        issues.append("Проверьте главы от 00:00, минимум три, интервал от 10 секунд")
    if len(description) > 5000:
        issues.append("Описание длиннее 5000 знаков")

    tags = read("03-теги.txt")
    items = tags.split(", ")
    if (len(items) != 20 or "\n" in tags or len(set(tags.casefold().split(", "))) != 20
            or any(not tag or tag.strip() != tag or "," in tag or "#" in tag for tag in items)):
        issues.append("Нужны 20 разных тегов без хештегов, одна строка через запятую и пробел")
    if len(tags) + 2 * sum(" " in tag for tag in items) > 500:
        issues.append("Проверьте лимит поля тегов в YouTube")
    review = read("04-редактору-перед-публикацией.md")
    for key in ("Кому пишем", "Цель текста", "Потребность читателя", "Ожидаемый результат",
                "Источники", "A", "B", "C", "Основная пара", "После совместного просмотра",
                "Проверки", "Осталось проверить"):
        if review and not re.search(rf"^{key}[ \t]*—[ \t]+[^\s\[]", review, re.M):
            issues.append("Заполните в заметке редактору — " + key)
    read("05-вступительная-нарезка.md")
    if not issues:
        print("Основные файлы и проверенные технические параметры в порядке.")
    print("Вручную проверьте смысл, цитаты и границы трёх фрагментов, последнюю главу, фото, права и переходы.")
    return issues


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, nargs="?", help="Папка полного выпуска, нужна библиотека Pillow")
    parser.add_argument("--lpf", type=Path, help="ZIP или корень editorial-lpf с папкой docs")
    args = parser.parse_args()
    rule = (TEMPLATES / "video-package.md").read_text(encoding="utf-8")
    print(rule.split("## До первого заголовка")[1].split("### Как выбрать")[0].strip())
    issues = []
    if args.lpf:
        issues.extend(check_sources(args.lpf))
    else:
        print("Внешний LPF не сравнивался. Для сверки укажите --lpf ПУТЬ.")
    if args.folder:
        issues.extend(check_package(args.folder))
    for issue in issues:
        print("•", issue)
    print("Сверьте общее обещание обложки, названия и первых строк с конкретным эпизодом.")
    return int(bool(issues))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ImportError:
        sys.exit("Для проверки обложек установите Pillow или проверьте файлы вручную по шаблону.")
    except (OSError, ValueError, BadZipFile, RuntimeError) as error:
        sys.exit(f"Проверка не завершена — {error}")

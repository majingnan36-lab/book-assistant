import re
from dataclasses import dataclass
from statistics import median


FRONT_PAGES = 5
TITLE_LABEL = r"(?:书\s*名|题名|作品名|Book\s+Title|Title)"
AUTHOR_LABEL = r"(?:作\s*者|著\s*者|编著者|编\s*著|主\s*编|Authors?|Written\s+by)"
COLON = r"[：:﹕]"
CJK_SPACE = re.compile(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])")
NON_TITLE = re.compile(
    r"^(?:目录|目次|版权(?:信息|声明|页)?|出版说明|内容简介|序言|前言|扉页|封面|Contents|Table of Contents|Copyright|Title Page|Untitled|Microsoft Word)(?:\s|$)"
    r"|^(?:第[一二三四五六七八九十百零〇\d]+[章节篇卷]|Chapter\s+\w+|ISBN\b|https?://|©)"
    r"|(?:出版社|出版发行|责任编辑|著作权|\bPublishing\b|\bUniversity Press\b|\bAll rights reserved\b)", re.I
)
NON_AUTHOR = re.compile(
    r"\d|@|[<>/\\:：。！？;；]|出版社|责任编辑|出版|翻译|校订|插图|工作室|编辑部|有限公司|\b(?:Adobe|Microsoft|Administrator|Unknown|Publishing|Press|Edition|Notes|Guide|Copyright|Anonymous|Guest)\b", re.I
)
ROLE = re.compile(r"^(?:(?:[\[［【〔（(][^\]］】〕）)]{1,14}[\]］】〕）)])\s*)+")
TITLE_DECORATORS = " \t《》〈〉\"“”‘’"


@dataclass(frozen=True)
class FrontLine:
    text: str
    size: float
    box: tuple[float, float, float, float]


def tidy(value):
    return CJK_SPACE.sub("", " ".join((value or "").split())).strip(TITLE_DECORATORS)


def title_value(value):
    value = tidy(value)
    if not 2 <= len(value) <= 120 or NON_TITLE.search(value):
        return ""
    if not any(ch.isalpha() for ch in value) or re.search(r"\.(?:docx?|pdf)$", value, re.I):
        return ""
    return value


def author_value(value):
    value = ROLE.sub("", " ".join((value or "").split())).strip(TITLE_DECORATORS)
    if value.endswith("译"):
        both = re.fullmatch(r"(.+?)\s*(?:编著|著|主编)[\s，,；;|]*(.{1,28})译", value)
        if not both:
            both = re.fullmatch(r"(.+?)(?:[\s，,；;|]+|(?<=[A-Za-z])(?=[\u3400-\u9fff]))([\u3400-\u9fff·]{1,12})\s*译", value)
        if not both:
            return ""
        value = both[1]
    value = tidy(value)
    value = re.sub(r"\s*(?:编著|著|主编)$", "", value).strip()
    if not 2 <= len(value) <= 100 or NON_AUTHOR.search(value) or not any(c.isalpha() for c in value):
        return ""
    return value


def labelled_value(lines, prefix):
    label = re.compile(rf"^{prefix}(?:\s*{COLON}\s*|\s+)(.+)$", re.I)
    bare = re.compile(rf"^{prefix}\s*{COLON}?$", re.I)
    for index, line in enumerate(lines):
        match = label.match(line.text)
        if match and not re.match(r"^(?:Title Page|Book Title Page)$", line.text, re.I):
            yield match[1]
        elif bare.fullmatch(line.text) and index + 1 < len(lines):
            following = lines[index + 1]
            if following.box[1] - line.box[3] <= max(line.size, 14) * 2.5:
                yield following.text


def explicit_author(lines):
    for value in labelled_value(lines, AUTHOR_LABEL):
        author = author_value(value)
        if author:
            return author
    for line in lines:
        match = re.fullmatch(r"(?:By\s+(.+)|(.{2,74}?)(?:\s*编著|\s*著|\s*主编))", line.text, re.I)
        if match:
            candidate = match[1] or match[2]
            if len(candidate) > 22 and not re.search(r"[\u3400-\u9fff]", candidate):
                if len(candidate.split()) > 7:
                    continue
            author = author_value(candidate)
            if author:
                return author
    return ""


def front_lines(page, textpage):
    data = page.get_text("dict", textpage=textpage, sort=True, flags=0)
    return [FrontLine(" ".join("".join(span["text"] for span in line["spans"]).split()),
                      max(span["size"] for span in line["spans"]), tuple(line["bbox"]))
            for block in data["blocks"] if block["type"] == 0
            for line in block["lines"] if line["spans"]]


def cover_title(lines, height):
    sizes = [line.size for line in lines if line.text]
    if not sizes:
        return None
    cutoff = max(17, min(33, median(sizes) * 1.22))
    author_pattern = re.compile(rf"^{AUTHOR_LABEL}|^(?:by\s+)|(?:著|主编|译)$", re.I)
    eligible = [(index, line) for index, line in enumerate(lines) if line.size >= cutoff
                and line.box[1] < height * 0.72 and len(line.text) <= 75 and title_value(line.text)
                and not author_pattern.search(line.text) and not re.search(r"[。！？.]$", line.text)]
    if not eligible:
        return None
    index, first = max(eligible, key=lambda item: (item[1].size, -item[0]))
    selected = [first]
    for next_index, line in eligible:
        last = selected[-1]
        if (next_index == index + len(selected) and 0.87 <= line.size / first.size <= 1.14
                and -last.size * 0.25 <= line.box[1] - last.box[3] <= last.size * 0.9):
            selected.append(line)
            if len(selected) == 3:
                break
    name = title_value(" ".join(line.text for line in selected))
    return (name or first.text, first, selected[-1])


def bare_cover_author(lines, first, last, width):
    for line in lines:
        if not 5 <= line.box[1] - last.box[3] <= first.size * 4.5 or line.size > first.size * 0.8:
            continue
        candidate = author_value(line.text)
        if not candidate or abs((line.box[0] + line.box[2] - width) / 2) > width * 0.15:
            continue
        if re.fullmatch(r"[赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦许何吕张孔曹严华金魏陶姜谢邹苏潘葛范彭刘马宋高林徐梁罗黄叶邓唐胡郭萧顾方欧][\u3400-\u9fff]{1,2}", candidate):
            if candidate[-1] not in "传集录版卷篇册":
                return candidate
        words = candidate.split()
        if 2 <= len(words) <= 3 and words[0] not in {"A", "An", "The", "New", "First"}:
            if all(re.fullmatch(r"[A-Z][A-Za-z’'\-]{1,24}|[A-Z]\.", word) for word in words):
                return candidate
    return ""


def detect_metadata(front, pdf_metadata):
    title = ""
    author = ""
    for lines, _, _ in front:
        title = title or next((value for item in labelled_value(lines, TITLE_LABEL) if (value := title_value(item))), "")
        author = author or explicit_author(lines)
    if not author:
        author = author_value(pdf_metadata.get("author"))
    for lines, width, height in front[:3]:
        featured = cover_title(lines, height)
        if featured:
            name, first, last = featured
            title = title or name
            author = author or bare_cover_author(lines, first, last, width)
            break
    return title or title_value(pdf_metadata.get("title")), author

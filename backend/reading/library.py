import json
import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path


TERM_PATTERN = re.compile(r"[\u3400-\u9fff]+|[a-z0-9]+")
# Map everyday phrasing to headings and phrases used by this edition.
TOPIC_TERMS = (
    (r"道歉|认错|赔礼|冤枉|误会.*解释|我.{0,9}(?:搞错|看错|说错|误解|弄错)|发现.{0,6}错", "如果你错了就承认 错误 承认 道歉"),
    (r"争吵|吵架|争论|反驳|分歧|抬杠|意见不合|辩论", "你不可能在争辩中获胜 如何避免制造敌人 争辩 尊重意见"),
    (r"批评|指出.{0,8}(?:问题|错误|不足)|给.{0,5}反馈|说重了|纠正", "如何批评才不致招怨 如果你必须批评 先说出你自己的错误 让对方保持他的面子"),
    (r"倾听|聆听|打断|接话|聊天|冷场|谈吐", "如何养成优美而得人好感的谈吐 如何使人感到兴趣 善于听"),
    (r"建立关系|认识新|交朋友|打招呼|融入|第一印象|陌生人", "如何给人好印象 如果这样做你将到处受欢迎 真诚关心他人"),
    (r"抱怨|投诉|发脾气|生气|发火|很气", "处理一个抱怨者的安全手法 使你走上理智的大路 同情"),
    (r"合作|配合|催.{0,4}进度|请求|不愿帮|说服|拒绝配合|让.{0,5}愿意", "如何使人跟你合作 没有人喜欢接受命令 使人们乐意做你所要的事"),
    (r"表扬|夸奖|赞美|赏识|鼓励|失去信心", "与人相处的大秘窍 如何鼓励人们成功 诚恳赞赏"),
    (r"换位|站在.{0,6}角度|将心比心|共情|理解对方", "一个创造奇迹的公式 每个人所需要的 对方的观点 同情"),
    (r"丢脸|下不来台|尴尬|给.{0,3}台阶|留面子", "让对方保持他的面子 伤害自尊"),
    (r"婚姻|夫妻|伴侣|丈夫|妻子|老公|老婆", "如何最快速的自掘婚姻的坟墓 使人快乐的方法 如果你要快乐别忽略了这些"),
)


def terms(value: str) -> list[str]:
    tokens = []
    for match in TERM_PATTERN.findall(unicodedata.normalize("NFKC", value).lower()):
        if match.isascii() or len(match) == 1:
            tokens.append(match)
        else:
            tokens.extend(match[i:i + 2] for i in range(len(match) - 1))
    return tokens


@dataclass(frozen=True)
class Passage:
    id: str
    chapter: str
    title: str
    kind: str
    pages: tuple[int, int]
    text: str


CHAPTER_NUMBER = re.compile(r"第[零〇一二三四五六七八九十百千两0-9]+章")
CHAPTER_OVERVIEW = re.compile(
    r"(?:概括|总结|概述|梳理|介绍)(?:一下|下)?(?:这本书|书里|本书|书中)?[「“《]?第[^章]{1,8}章"
    r"|章[」”》]?(?:的|主要|都|大概|具体|到底)*(?:内容|大意|概述|总结|讲了什么|讲的什么|讲什么|说了什么)"
)


def chapter_overview(question, passages, limit=12):
    """Sample distinct sections for single-chapter summaries, preserving book order."""
    question = re.sub(r"\s+", "", question)
    if not CHAPTER_OVERVIEW.search(question) or re.search(r"目录|版权页", question):
        return []
    numbers = CHAPTER_NUMBER.findall(question)
    if len(numbers) != 1:
        return []
    groups = {}
    for index, passage in enumerate(passages):
        path = re.sub(r"\s+", "", passage.chapter)
        if "目录" in path or "版权页" in path or numbers[0] not in CHAPTER_NUMBER.findall(path):
            continue
        text = re.sub(r"\s+", "", passage.text)
        if not text or text == re.sub(r"\s+", "", passage.title) or text == numbers[0]:
            continue
        groups.setdefault(path, []).append(index)
    # Spread a limited evidence budget across sections before adding more from long ones.
    sections = list(groups.values())
    if limit <= 1:
        return [passages[sections[0][0]]] if sections and limit == 1 else []
    if len(sections) > limit:
        sections = [sections[round(i * (len(sections) - 1) / (limit - 1))] for i in range(limit)]
    # Allocate extra slots to the longest underrepresented sections. Sample
    # across the whole section even if the book has no subsection headings.
    quotas = [1] * len(sections)
    for _ in range(limit - len(sections)):
        available = [i for i, section in enumerate(sections) if quotas[i] < len(section)]
        if not available:
            break
        quotas[max(available, key=lambda i: len(sections[i]) / quotas[i])] += 1
    selected = []
    for section, count in zip(sections, quotas):
        if count == 1:
            selected.append(section[0])
        else:
            selected.extend(section[round(i * (len(section) - 1) / (count - 1))] for i in range(count))
    return [passages[index] for index in sorted(selected)]


class Library:
    def __init__(self, path: Path, use_book_topics: bool = False, card_file: Path | None = None,
                 *, use_curated_guide: bool = True):
        self.topic_terms = TOPIC_TERMS if use_book_topics else ()
        self.use_curated_guide = use_curated_guide
        self.passages = []
        self.titles = []
        with path.open(encoding="utf-8-sig") as source:
            for line in source:
                if not line.strip():
                    continue
                row = json.loads(line)
                start, end = row["pdf_page_span"]
                if not 1 <= start <= end:
                    raise ValueError("切片的 PDF 页码无效")
                self.passages.append(Passage(row["chunk_id"], row["chap_path"],
                    row["section_title"], row["type"], (start, end), row["text"].strip()))
                self.titles.append(set(terms(row["section_title"])) | set(terms(row.get("subsection") or "")))
        if not self.passages or len({p.id for p in self.passages}) != len(self.passages):
            raise ValueError("切片为空或编号重复")

        self.by_id = {passage.id: passage for passage in self.passages}
        card_file = card_file or path.with_name("card-index.json")
        self.cards = json.loads(card_file.read_text(encoding="utf-8")) if card_file.is_file() else []
        self.triggers = [(set(terms(question)), card["chunks"][:10])
                         for card in self.cards
                         for question in dict.fromkeys([*card["questions"], card.get("learning", {}).get("daily", "")])
                         if question]
        self.index = [Counter(terms(p.text)) for p in self.passages]
        self.lengths = [sum(doc.values()) for doc in self.index]
        self.average_length = max(1, sum(self.lengths) / len(self.lengths))
        counts = Counter(token for doc, title in zip(self.index, self.titles) for token in doc.keys() | title)
        size = len(self.passages)
        self.idf = {token: math.log1p((size - frequency + 0.5) / (frequency + 0.5))
                    for token, frequency in counts.items()}

    def search(self, question: str, previous: str = "", *, guided: bool = False) -> list[Passage]:
        page = re.search(r"第\s*(\d{1,6})\s*页", question)
        if page:
            number = int(page[1])
            return [p for p in self.passages if p.pages[0] <= number <= p.pages[1]][:10]
        overview = chapter_overview(question, self.passages)
        if overview:
            return overview
        weights = dict.fromkeys(terms(question), 1.0)
        followup = re.search(r"^\s*(?:那|如果他|如果她|如果对方|换一|能不能再|具体呢|然后呢|再举|这该|这个方法)", question)
        query = question
        if previous and (guided or followup or len(weights) < 7):
            query += " " + previous
            for token in terms(previous):
                weights.setdefault(token, 0.35)
        for pattern, vocabulary in self.topic_terms:
            if re.search(pattern, query):
                for token in terms(vocabulary):
                    weights.setdefault(token, 0.62)

        card_scores = {}
        query_terms = set(terms(query if guided else question))
        for trigger, ids in self.triggers:
            overlap = trigger & query_terms
            if len(overlap) < 3 or len(overlap) < 0.25 * min(len(trigger), len(query_terms)):
                continue
            score = min(18.0, sum(self.idf.get(token, 2.5) for token in overlap))
            for position, chunk_id in enumerate(ids):
                boost = score / (1.3 + position * 0.28)
                card_scores[chunk_id] = max(card_scores.get(chunk_id, 0.0), boost)

        ranked = []
        for index, passage in enumerate(self.passages):
            score = card_scores.get(passage.id, 0.0)
            length_factor = 1.2 * (0.25 + 0.75 * self.lengths[index] / self.average_length)
            for token, weight in weights.items():
                frequency = self.index[index].get(token, 0)
                boost = 1.8 if token in self.titles[index] else 0.0
                if frequency:
                    boost += frequency * 2.2 / (frequency + length_factor)
                score += boost * weight * self.idf.get(token, 0.0)
            if score:
                if passage.kind in {"章末结论", "主干提要", "概念提要"}:
                    score *= 1.12
                ranked.append((score, index))
        ranked.sort(key=lambda item: (-item[0], item[1]))
        if not ranked:
            return []

        selected = []
        chapters = Counter()
        minimum_score = 0.45 if len(self.passages) < 8 else 1.5
        for score, index in ranked:
            if score < max(minimum_score, ranked[0][0] * 0.16) or len(selected) == 11:
                break
            chapter = self.passages[index].chapter
            if chapters[chapter] < 4:
                selected.append(index)
                chapters[chapter] += 1

        # Keep nearby explanation or examples for the strongest passages.
        for index in selected[:4]:
            for neighbor in (index - 1, index + 1):
                if 0 <= neighbor < len(self.passages) and neighbor not in selected:
                    if self.passages[neighbor].chapter == self.passages[index].chapter:
                        selected.append(neighbor)
                        break
        return [self.passages[index] for index in selected]

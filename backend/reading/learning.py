"""Reading paths and exercises grounded in a book's indexed passages."""

import re
from collections import defaultdict

from pydantic import BaseModel, Field

from backend.reading.library import terms


BOOK_PATHS = {
    "carnegie": {
        "summary": "卡耐基从日常待人、结识新朋友、处理分歧、给人反馈讲到家庭相处。他借故事说明，尊重、倾听和真诚的肯定会怎样影响一次谈话。",
        "use": "适合拿一件具体的小事来读，比如初次见面冷场、会议上意见不合，或有意见却不知怎样开口。",
        "limits": "案例来自特定时代。遇到反复越界或权力失衡时，仍要考虑安全、规则和个人边界。",
        "topics": (
            ("K007", "从倾听开始", "聊天时，你最容易卡在开场、接话，还是快结束的时候？",
             "先听清对方正在关心什么，再顺着一个细节问下去。你可以试试把话题多留给对方一会儿。",
             "和一位刚认识的同事聊天。对方说「我周末带孩子去爬山了」。用一句话接住这个话题。",
             "对方是否愿意多说一点？你新知道了什么？"),
            ("K011", "意见不同也能继续谈", "上次意见不合时，你最希望讨论能解决什么？",
             "可以承认对方的顾虑，再说明自己看到的事实。这样既能表达分歧，也给对方留出解释的机会。",
             "同事说「你的建议会拖慢进度」。请用两句话回应，先确认对方的顾虑，再说明你想一起核实什么。",
             "谈话有没有回到具体问题？对方还有哪些顾虑？"),
            ("K022", "给反馈时先说具体事实", "对方做了什么，让你觉得有必要给反馈？",
             "先把你真正认可的地方说具体，再指出需要调整的一件事。对方会更容易听清你的要求。",
             "同事完成了报告，可有一项数据需要核对。试着给出两句具体反馈。",
             "对方能否复述你希望改哪一处？"),
            ("K036", "把尊重带回日常关系", "家里哪一个小场景最容易让你们说话带着火气？",
             "熟悉的人也需要被礼貌对待。先从一个经常发生的小请求练起。",
             "家人忘了答应你的事。请写一句礼貌且明确的提醒。",
             "你想得到的回应有没有变得更清楚？"),
        ),
        "scenes": (
            ("与人意见不一致时，容易争起来", "我与人意见不一致时，容易争起来。"),
            ("想拒绝别人，又担心伤感情", "我想拒绝别人，但又担心伤感情。"),
            ("跟不熟悉的人相处，不知道聊什么", "我跟不熟悉的人相处时，不知道可以聊些什么。"),
        ),
    },
    "ebb83f3f280f059a0b3bdcba8074f55fb9e609e62da7c29865a9b5490fe97e7b": {
        "summary": "这本书从「感觉懂了」出发，讨论人怎样用已有知识判断新情况。作者接着区分记住与学会，解释例子与规则如何配合，以及怎样诊断学习困难、设计材料并验证效果。",
        "use": "适合用在读完就忘、听懂却不会做、换一个题型就卡住，或练了很多却不知道有没有进步的时候。",
        "limits": "书中的术语属于作者提出的学习框架。迁移效果要用具体任务观察，有些技能还需要持续练习和反馈。",
        "topics": (
            ("K022", "分清记住与学会", "你卡住的是想不起内容，还是想得起来却不知道什么时候用？",
             "先看看你能否复述旧材料，再试着在一个新例子里用它。这两次表现可以帮你找到卡住的地方。",
             "选一个最近学过的概念。写出一个能检测复述的题，再写一个要在新情境里使用它的题。",
             "哪个任务更能暴露你还不会的部分？"),
            ("K028", "把例子加工成学习材料", "你现在手里的例子哪部分最难用到别的题上？",
             "把例子拆开，找出哪些条件让结论成立。再改一处条件看看结论会不会变，就能看出例子真正教会了你什么。",
             "挑一个解过的例题，只改一个条件，猜结论会怎样变，并说出理由。",
             "改变哪一个条件最能帮你看出原理的适用范围？"),
            ("K032", "用没见过的题检验", "你最近独立做一道新题时，从哪一步开始卡住？",
             "拿一道没做过、结构相似的题，在没有提示的情况下试一次，再记录你用了什么办法。",
             "为一个你想掌握的概念设计一道未见题，说明怎样的作答才算达到了目标。",
             "做对是因为认出了旧题，还是能说明自己为何选了这个方法？"),
            ("K035", "规划自己的学习目标", "这次学习完成后，你最希望能独立做成什么？",
             "把「我想学会」写成一个可观察的能力，再把它拆成需要练习的几个小判断。",
             "把「我想学会做表格」改写成一个可验证的目标，再列出两项需要先掌握的能力。",
             "目标能否指导你选择下一份练习材料？"),
        ),
        "scenes": (
            ("书看懂了，一到做题就懵", "我觉得书看懂了，可一到做题就懵。"),
            ("刷了很多题，换个题型还是不会", "我刷了很多题，可题目换个样子还是不知道怎么下手。"),
        ),
    },
    "d4dbb6f9df6468016dbb865bd78f6a4b50d602736a5c6705db67d00f100c06af": {
        "summary": "这部文集收录了不同历史时期的文章，包含社会调查、认识与实践、历史形势和组织工作的讨论。入门可以先沿着三个问题读：怎样取得材料、怎样用实践检验判断、怎样分析复杂处境。",
        "use": "适合从一条未经核实的判断、一个容易被空谈拖住的问题，或多项工作如何安排优先顺序开始读。",
        "limits": "文章有具体的历史对象和写作背景。生活练习是对部分方法的延伸，讨论原文时应回到文章的时间和语境。",
        "reviews": {
            "K001": "先写下要核实的说法，再选一份可以复查的记录。比如，查需求变更单或确认邮件，核对改动日期、范围和对排期的影响。会上先说已核实的事实，也列出仍待核实的原因。",
        },
        "topics": (
            ("K001", "先调查，再下判断", "你现在的判断依据里，有哪些是你亲自核实的？",
             "先列出听说的内容和亲自看到的事实，再决定最需要核实哪一条。",
             "两位同事对项目延期的原因说法不同。选出一条最值得核实的事实，说说你会去哪儿核实。",
             "新材料让你保留了什么判断，又改变了什么判断？"),
            ("K007", "用实践检验判断", "哪一个能观察到的结果会让你改变这个判断？",
             "把判断写成一个能验证的预期，再通过范围有限的尝试观察实际结果。",
             "有人说把周会缩短一半效率会更高。你会怎样小范围试一次？请写出一个检验指标。",
             "一次尝试的结果还可能受哪些条件影响？"),
            ("K013", "在复杂问题里找重点", "如果只能先处理一项阻碍，你会选哪个？",
             "把几项相互影响的难题列出来，看看哪一项发生变化时，最可能带动其他问题一起变化。",
             "一项任务同时缺资料、缺时间、分工不清。选一项先处理，并给出你需要核实的依据。",
             "处理这一项之后，其他阻碍有没有随之变化？"),
        ),
        "scenes": (
            ("听了几种说法，还不知道该信哪一个", "对同一件事我听到了几种不同的说法，还不知道怎么判断。"),
            ("手上的事情太多，不知道先解决哪个", "我手上同时有好几项难题，不知道先解决哪个。"),
        ),
    },
    "ceaac63f104ffc0e815658a038ee749b552821c27c3c6bac2134c18f0cd0c7d3": {
        "summary": "海格士多姆用巴菲特的投资案例解释如何像企业所有者一样分析股票。阅读可以从理解企业、看待市场报价开始，再走到股东收益和内在价值。全书还梳理了企业、管理、财务和市场四方面的投资准则。",
        "use": "适合想读懂企业投资案例，或想弄清市场报价、账面利润和估值各自代表什么的读者。",
        "limits": "书中的案例和附录数据来自特定历史时期。估值练习用来理解假设怎样影响结论，书中数据应按原文页码核对。",
        "topics": (
            ("K001", "像分析一家企业那样分析股票",
             "如果暂时看不到股价，你会先了解这家公司哪件事？",
             "先说清企业卖什么、谁为它付钱、利润从哪里来，再考虑自己是否能判断这些情况会怎样变化。",
             "挑一家熟悉的虚构企业，用三句话分别解释它的客户、赚钱方式和最大经营风险。",
             "哪一个判断有经营事实支持？哪一个还需要找资料？"),
            ("K002", "理解市场先生的报价", "看到报价下跌时，你已经核实了哪些经营变化？",
             "每天的报价给了你一个可以接受或放过的交易机会。分析时可以分开记录价格变化和经营情况变化。",
             "假设同一家企业两天的报价分别是 100 元和 80 元，但暂时没有新的经营信息。分别写下已经知道的事实和还要核实的问题。",
             "你能指出哪些变化发生在报价上，哪些变化目前还无法判断吗？"),
            ("K019", "从账面利润走到股东收益", "账上的利润里，有哪些部分可能没有变成可用的现金？",
             "把非现金费用和维持正常经营需要投入的钱分别记下，再比较账面利润和估算出的股东收益。",
             "假设一家企业净利润为 100 万元，折旧为 20 万元，维持经营所需资本支出为 35 万元。先忽略营运资本变化，写出估算及它依赖的假设。",
             "如果维持经营所需的投入被低估，你的估算会受什么影响？"),
            ("K022", "用现金流理解内在价值", "做估算时，你最不确定的是未来现金流，还是折现率？",
             "把未来现金流按时间折算到今天，再观察不同假设会让估算结果变化多少。",
             "假设某个案例只有一年后的一笔 110 元现金流。分别用 10% 和 20% 的折现率算现值，比较两个结果。",
             "如果未来现金流也不确定，你会怎样用几种情境表达估值范围？"),
        ),
        "scenes": (
            ("报价下跌，我有点想跟着行动", "今天报价下跌，我该跟着它行动吗？"),
            ("公司账上有利润，我想看懂现金收益", "公司有账面利润，书里怎么估算股东收益？"),
            ("我想理解内在价值是怎么估出来的", "能用一个简单的例子解释书里的现金流贴现吗？"),
        ),
    },
}


def source_for(passage, quote, pdf_url):
    return {"id": passage.id, "chapter": passage.chapter, "title": passage.title,
            "pages": passage.pages, "quote": quote, "url": f"{pdf_url}#page={passage.pages[0]}"}


class SourceRequest(BaseModel):
    id: str = Field(max_length=48)
    quote: str = Field(min_length=8, max_length=120)


def verified_sources(requests, passages, pdf_url, *, checks=None):
    allowed = {passage.id: passage for passage in passages}
    sources = []
    used = set()
    for source in requests:
        passage = allowed.get(source.id)
        quote = "".join(source.quote.split())
        if passage is None:
            status = "unknown"
        elif source.id in used:
            status = "duplicate"
        elif len(quote) < 8:
            status = "short"
        else:
            # Use the original quotation, preserving punctuation and whitespace.
            pattern = r"\s*".join(map(re.escape, quote))
            original = re.search(pattern, passage.text)
            status = "verified" if original else "mismatch"
            if original:
                used.add(source.id)
                sources.append(source_for(passage, original.group(), pdf_url))
        if checks is not None:
            checks.append({"id": source.id, "status": status})
    return sources


def study_card(card, library, pdf_url):
    passages = [library.by_id[cid] for cid in card["chunks"] if cid in library.by_id]
    if not passages:
        return None
    learning = card.get("learning", {})
    excerpt = passages[0].text
    return {
        "id": card["id"], "title": card["title"],
        "daily": learning.get("daily") or card["questions"][0],
        "clarification": learning.get("clarification") or "最近一次遇到类似情况时，具体发生了什么？",
        "intro": learning.get("intro") or (excerpt[:150] + "…" if len(excerpt) > 150 else excerpt),
        "connections": learning.get("connections") or "、".join(dict.fromkeys(p.title for p in passages[:3])),
        "exercise": learning.get("exercise") or "选一个与你有关的场景，试着用自己的话说说这一节的想法怎样帮你观察它。",
        "reflection": learning.get("reflection") or "试过之后，哪一个结果能帮你判断这个方法是否适用？",
        "sources": [source_for(p, p.text[:180].rstrip(), pdf_url) for p in passages[:4]],
    }


def chapter_cards(library):
    chapters = defaultdict(list)
    for passage in library.passages:
        if passage.text:
            chapters[passage.chapter or passage.title].append(passage)
    groups = list(chapters.items())
    if len(groups) == 1:
        sections = defaultdict(list)
        for passage in groups[0][1]:
            sections[passage.title].append(passage)
        groups = list(sections.items())
    if len(groups) == 1 and len(groups[0][1]) > 3:
        passages = groups[0][1]
        count = min(5, (len(passages) + 2) // 3)
        groups = []
        for number in range(count):
            group = passages[number * len(passages) // count:(number + 1) * len(passages) // count]
            groups.append((f"PDF 第 {group[0].pages[0]}–{group[-1].pages[1]} 页", group))
    if len(groups) > 5:
        groups = [groups[i * (len(groups) - 1) // 4] for i in range(5)]
    cards = []
    for title, passages in groups:
        positions = sorted({0, len(passages) // 2, len(passages) - 1})
        cards.append({"id": f"chapter-{passages[0].id}", "title": title,
                      "questions": [f"「{title}」讨论了什么？"],
                      "chunks": [passages[position].id for position in positions]})
    return cards


def matched_card(library, query, passages, pdf_url):
    query_terms = set(terms(query))
    hits = {passage.id for passage in passages[:6]}
    best = None
    best_score = 0
    for card in library.cards:
        overlap = len(hits.intersection(card["chunks"][:10]))
        if not overlap:
            continue
        keywords = set(terms(card["title"]))
        prompts = [*card["questions"], card.get("learning", {}).get("daily", "")]
        score = max((len(query_terms.intersection(keywords | set(terms(prompt)))) for prompt in prompts), default=0)
        if score >= 3 and score + overlap > best_score:
            best = card
            best_score = score + overlap
    return study_card(best, library, pdf_url) if best else None


def build_guide(book, library):
    pdf_url = book["pdf_url"]
    catalog = library.cards or chapter_cards(library)
    cards = {card["id"]: item for card in catalog if (item := study_card(card, library, pdf_url))}
    path = BOOK_PATHS.get(book["id"]) if library.use_curated_guide else None
    if not path:
        topics = list(cards.values())[:5]
        section_names = "、".join(f'「{item["title"]}」' for item in topics)
        return {
            "summary": f"从原文选取的入门主题包括{section_names}。可以选一节读下去，再把内容联系到一个熟悉的例子。"
                       if topics else "暂时没有足够的原文生成入门路径。",
            "use": "", "limits": "导览依据已收录的原文。如果片段不足，助手会说明还有哪些内容无法从书中核对。",
            "topics": topics, "scenes": [], "from_chapters": not library.cards,
        }
    topics = []
    for card_id, title, clarification, intro, exercise, reflection in path["topics"]:
        if card := cards.get(card_id):
            connections = f'{card["title"]} · {card["connections"]}'
            if topics:
                connections = f'可以先学「{topics[-1]["title"]}」。关联阅读：{connections}'
            topics.append({**card, "title": title, "clarification": clarification,
                           "intro": intro, "exercise": exercise, "reflection": reflection,
                           "review": path.get("reviews", {}).get(card_id, ""),
                           "connections": connections})
    return {
        "summary": path["summary"], "use": path["use"], "limits": path["limits"],
        "topics": topics or list(cards.values())[:5],
        "scenes": [{"label": label, "prompt": prompt} for label, prompt in path["scenes"]],
    }

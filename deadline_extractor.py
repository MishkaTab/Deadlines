#!/usr/bin/env python3
"""
deadline_extractor.py
=====================
Detects deadline-related messages in chat text (Telegram groups) and extracts
structured fields. English + Russian. Pure standard library (Python 3.8+),
deterministic, no models to download, safe to call on every incoming message.

Usage
-----
    from deadline_extractor import extract

    result = extract("ДЗ по матану сдать до пятницы 23:59", message_date=msg.date)
    if result.is_relevant:
        for d in result.deadlines:
            d.title, d.description, d.submission_date, d.time

`message_date` is the moment the message was sent. Relative expressions
("tomorrow", "friday", "in 3 days") are resolved against it. Pass it in the
group's LOCAL timezone (Telegram's `message.date` is UTC; convert it first).
Defaults to datetime.now().

Result
------
    ExtractionResult
        is_relevant : bool          message contains at least one deadline
        confidence  : float 0..1    probability-like score (0.5 = decision boundary)
        deadlines   : [Deadline]    one per deadline found (a message may list several)
        .primary                    first deadline or None
        .to_dict() / .to_json()

    Deadline
        title               short label, e.g. "Lab 3 for Physics"
        description         extra details from the message ("" if nothing beyond the above)
        submission_date     "YYYY-MM-DD"
        time                "HH:MM" (24h) or None
        date_is_approximate True for vague dates ("next week", "end of month") and for
                            dates inferred from a bare time ("submit by 6pm")
        confidence          0..1
        entities            [Entity(label, text, start, end)] for highlighting,
                            labels: DATE, TIME, TASK, CUE. Offsets are Python str indices
                            into the original message (Telegram entity offsets are UTF-16;
                            convert if the text contains emoji).

How it works
------------
1. Normalize (lowercase, ё->е, URLs/@mentions/emails blanked with spaces so offsets
   stay valid).
2. Temporal entity recognition by regex grammars: absolute dates (12.12, 12/12/2026,
   2026-12-12, "12 December", "Dec 12th", "12 декабря"), relative dates (today, tomorrow,
   "in 3 days", "next Monday", "в пятницу", "до конца недели"), times (23:59, 5pm, "at 5",
   "в 18.00", "в 6 вечера", noon, midnight, EOD). Overlaps are resolved longest-first,
   adjacent mentions of the same date ("Friday, Dec 12") are merged.
3. Segmentation into sentences/clauses; a message with several dates becomes several
   deadline candidates ("Math due Mon, Physics due Wed").
4. Relevance scoring per candidate: deadline cues (deadline/due/submit/дедлайн/сдать),
   task nouns (homework/exam/lab/ДЗ/зачёт), reminder words, "by/до" before the date,
   minus penalties (questions, social plans, past tense, cancellations, past dates).
   A candidate is a deadline when score >= threshold (default 3.5).
5. Title = task noun phrase ("Lab 3 for Physics"), else the leftover text, else "Deadline".

Conventions worth knowing
-------------------------
* Bare weekday = next occurrence strictly after today ("friday" said on Friday = next week).
  "this friday" = upcoming one (today counts). "next friday" = Friday of next calendar week.
* Day-first numeric dates (12.05 = 12 May); pass day_first=False for US order.
  A date without a year that is >60 days in the past rolls to next year.
* Midnight and end-of-day mean 23:59 of the stated day. A bare hour 1-6 after
  "at/by/до/к" is read as PM ("by 5" = 17:00) unless am/pm/утра/вечера is given.
* "End of week" = Sunday, "end of month" = last day; both flagged approximate.

Tuning
------
    DeadlineExtractor(threshold=3.5, day_first=True)
Lower threshold = more recall, higher = more precision. All vocabulary lives in the
regex tables below; adding a language means adding words to those tables.

CLI
---
    python deadline_extractor.py "Lab 3 due Friday 23:59" [--now 2026-12-02T10:00]
"""
from __future__ import annotations

import calendar
import json
import math
import re
import sys
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Dict, List, Optional, Tuple

__all__ = ["extract", "DeadlineExtractor", "ExtractionResult", "Deadline", "Entity"]

DEFAULT_THRESHOLD = 3.5
MAX_TEXT_LEN = 4096          # Telegram's message limit
ROLL_FORWARD_DAYS = 60       # "10.01" sent on 2 Dec means next January
MAX_DESCRIPTION_LEN = 1000
HEADER_WEIGHT = 1.0          # share of a list header's cues ("Deadlines:") inherited by each item
SIBLING_WEIGHT = 0.6         # share of same-sentence sibling clauses' cues inherited


# =============================================================================
# Public data model
# =============================================================================
@dataclass
class Entity:
    label: str       # DATE | TIME | TASK | CUE
    text: str
    start: int
    end: int


@dataclass
class Deadline:
    title: str
    description: str
    submission_date: Optional[str]
    time: Optional[str]
    date_is_approximate: bool
    confidence: float
    entities: List[Entity] = field(default_factory=list)


@dataclass
class ExtractionResult:
    is_relevant: bool
    confidence: float
    deadlines: List[Deadline] = field(default_factory=list)

    @property
    def primary(self) -> Optional[Deadline]:
        return self.deadlines[0] if self.deadlines else None

    def to_dict(self) -> dict:
        return asdict(self)

    def to_json(self, **kwargs) -> str:
        kwargs.setdefault("ensure_ascii", False)
        return json.dumps(self.to_dict(), **kwargs)


# =============================================================================
# Vocabulary
# =============================================================================
_MONTHS: Dict[str, int] = {}
for _n, _names in enumerate(
    [
        "january jan январь января январе янв",
        "february feb февраль февраля феврале фев февр",
        "march mar март марта марте мар",
        "april apr апрель апреля апреле апр",
        "may май мая мае",
        "june jun июнь июня июне июн",
        "july jul июль июля июле июл",
        "august aug август августа августе авг",
        "september sept sep сентябрь сентября сентябре сен сент",
        "october oct октябрь октября октябре окт",
        "november nov ноябрь ноября ноябре ноя нояб",
        "december dec декабрь декабря декабре дек",
    ],
    start=1,
):
    for _w in _names.split():
        _MONTHS[_w] = _n
_MON_ALT = "|".join(sorted(_MONTHS, key=len, reverse=True))

_WD_EN = {
    "monday": 0, "mon": 0, "tuesday": 1, "tue": 1, "tues": 1, "wednesday": 2, "wed": 2,
    "thursday": 3, "thu": 3, "thur": 3, "thurs": 3, "friday": 4, "fri": 4,
    "saturday": 5, "sunday": 6,
}
_WD_RU_PREFIX = (("понедельник", 0), ("вторник", 1), ("сред", 2), ("четверг", 3),
                 ("пятниц", 4), ("суббот", 5), ("воскресень", 6))
_WD_RU_RE = (r"понедельник(?:а|у|е)?|вторник(?:а|у|е)?|сред(?:а|у|ы|е)|четверг(?:а|у|е)?|"
             r"пятниц(?:а|у|ы|е)|суббот(?:а|у|ы|е)|воскресень(?:е|я|ю)")
_WD_RU_ABBR = {"пн": 0, "вт": 1, "ср": 2, "чт": 3, "пт": 4, "сб": 5, "вс": 6}

_NUM_EN = r"\d{1,3}|a|an|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve"
_NUM_RU = r"\d{1,3}|один|одну|два|две|три|четыре|пять|шесть|семь|восемь|девять|десять"
_NUMW = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "один": 1, "одну": 1, "два": 2, "две": 2, "три": 3, "четыре": 4, "пять": 5,
    "шесть": 6, "семь": 7, "восемь": 8, "девять": 9, "десять": 10,
}

_ABBR = frozenset(
    "jan feb mar apr jun jul aug sep sept oct nov dec mon tue tues wed thu thur thurs fri "
    "no vs dr mr mrs ms prof etc eg ie approx fig pp p ch sec "
    "ул д г гг т тт пр им стр рис проф доц ст ауд каб тел руб коп мин сек ч".split()
)

# ---- deadline cues ----------------------------------------------------------
_STRONG = re.compile(
    r"""
    \bdead\s?lines?\b
  | (?<!was\s)(?<!were\s)\bdue\b(?!\s+to\b)
  | \bsubmit(?:s|ting)?\b | \bsubmissions?\b
  | \bhand(?:ing)?[\s-]?in\b | \bturn(?:ing)?[\s-]?in\b
  | \b(?:no|not)\s+later\s+than\b | \bcut[\s-]?off\b
  | \blast\s+day\s+(?:to|for|of)\b
  | \b(?:must|need(?:s)?\s+to|have\s+to|has\s+to)\s+(?:be\s+)?
      (?:submitted|sent|send|upload(?:ed)?|finished|finish|completed|complete|done|handed|pay|paid|register(?:ed)?)\b
  | \bд[еэ]длайн\w*
  | \bсрок\w*
  | \bсда(?:ть|ч[аеиуы]|ем|ете|ю|ют|вать|вай\w*)
  | \bсдайте\b
  | \bне\s+позднее\b | \bне\s+позже\b
  | \bпоследн\w+\s+день\b
    """,
    re.X,
)

_NOUN2_ALT = (  # strong task nouns
    r"lab\s+reports?|term\s+papers?|problem\s+sets?|case\s+stud(?:y|ies)|home\s?work|hw|"
    r"assignments?|essays?|coursework|course\s+work|thesis|theses|dissertations?|exams?|"
    r"examinations?|quiz(?:zes|es|s)?|midterms?|tests?|labs?|worksheets?|psets?|"
    r"assessments?|practicals?|"
    r"домашн\w+\s+(?:задани\w+|работ\w+)|контрольн\w+(?:\s+работ\w+)?|"
    r"лабораторн\w+(?:\s+работ\w+)?|курсов\w+(?:\s+работ\w+)?|дз|домашк\w*|задани\w+|"
    r"лаб\w*|лр|курсач\w*|диплом\w*|реферат\w*|эссе|кр|самостоятельн(?:ая|ую|ой|ые)|"
    r"экзамен\w*|зачет\w*|коллоквиум\w*|коллок\w*|тест\w*|квиз\w*|пересдач\w*|защит\w+|"
    r"практическ(?:ая|ую|ой|ие|их)|пз"
)
_NOUN1_ALT = (  # weaker task nouns
    r"projects?|presentations?|reports?|finals?|papers?|tasks?|readings?|applications?|"
    r"registrations?|payments?|tuition|invoices?|forms?|surveys?|proposals?|drafts?|fees?|bills?|"
    r"slides?|decks?|files?|documents?|"
    r"проект\w*|отчет\w*|доклад\w*|презентаци\w+|задач\w+|регистрац\w+|заявк\w+|оплат\w+|"
    r"взнос\w*|анкет\w+|опрос\w*|документ\w*|справк\w+|слайд\w*|файл\w*|материал\w*"
)
_NOUN2_RE = re.compile(r"\b(?:%s)\b" % _NOUN2_ALT)
_NOUN1_RE = re.compile(r"\b(?:%s)\b" % _NOUN1_ALT)
_NOUN_RE = re.compile(r"\b(?:%s|%s)\b" % (_NOUN2_ALT, _NOUN1_ALT))
_NEXT_NOUN = re.compile(r"[ \t]+(?:%s|%s)\b" % (_NOUN2_ALT, _NOUN1_ALT))
_NEG_BEFORE = re.compile(r"(?:\bno|\bнет|\bнету|\bбез|\bотмен\w*|cancel\w*)\s+(?:[\w'-]+\s+)?$")

_ACTION = re.compile(
    r"\b(?:send|upload|email|e-mail|attach|fill\s+(?:out|in)|sign\s+up|register|enroll|pay|"
    r"bring|finish|complete|prepare|solve|write|closes?|closing|expires?|expiry)\b"
    r"|\b(?:закрыва\w+|закро\w+|истекает)\b"
    r"|\b(?:отправ(?:ить|ьте|ь|лять)|присл(?:ать)|пришл(?:ите|и|ю)|скин(?:уть|ьте|ь)|"
    r"загруз(?:ить|ите|и)|выложи(?:ть|те)?|залей(?:те)?|прикреп(?:ить|ите|и)|"
    r"принес(?:ти|ите|и)|оплат(?:ить|ите)|подготов(?:ить|ьте|ь)|"
    r"зарегистриру(?:йтесь|йся|ться)|записа(?:ться|тся)|закончи(?:ть|те)|выполни(?:ть|те))\b"
)
_REMIND = re.compile(
    r"\b(?:reminder|remind(?:s|ing)?|don['’]?t\s+forget|do\s+not\s+forget|remember|heads\s?up|"
    r"attention|important|urgent|asap|notice|fyi)\b"
    r"|\b(?:напомин\w+|не\s+забуд\w+|не\s+забыва\w+|помним|внимание|важно|срочно|объявление)\b"
)
_RESCHEDULE = re.compile(
    r"\b(?:reschedul\w+|moved|postpon\w+|pushed\s+to|extended|prolonged|"
    r"перенес\w*|перенос\w*|сдвин\w+|продл\w+)\b"
)
_CANCEL = re.compile(
    r"\b(?:cancel(?:l)?ed|cancell?ation|called\s+off)\b"
    r"|\bno\s+(?:more\s+)?(?:homework|hw|assignments?|class(?:es)?|exams?|tests?|quiz(?:zes|es)?|lessons?|lectures?)\b"
    r"|\bотмен\w+|\bнет\s+(?:дз|домашк\w*|занятий|пар\w*|лекци\w+|контрольн\w+|экзамен\w*)\b"
    r"|\bничего\s+не\s+задали\b|\bне\s+задали\b"
)
_SOCIAL = re.compile(
    r"\b(?:party|parties|birthday|b-?day|bday|lunch|dinner|breakfast|movie|cinema|coffee|drinks|"
    r"beer|pizza|barbecue|bbq|hang\s?out|concert|meet(?:ing|s|up)?|catch\s+up|stand-?up|call|"
    r"день\s+рождени\w+|днюх\w*|др|вечеринк\w*|тусовк\w*|тусим|обед\w*|ужин\w*|завтрак\w*|"
    r"кино|кофе|пиво|пицц\w*|шашлык\w*|погуля\w+|гулять|поход\w*|концерт\w*|свидани\w+|"
    r"встреч\w+|встретимся|созвон\w*|созвонимся|собираемся)\b"
)
_PAST = re.compile(
    r"\b(?:submitted|handed\s+in|turned\s+in|was\s+due|were\s+due|had\s+been\s+due|missed|"
    r"already\s+(?:sent|done|finished|submitted)|"
    r"сдал\w*|опоздал\w*|пропустил\w*|был\s+дедлайн|был\s+срок|уже\s+(?:отправил\w*|сделал\w*))\b"
)
_FIRST_PERSON = re.compile(
    r"\b(?:i['’]?ll|i\s+will|i['’]m\s+going\s+to|i\s+am\s+going\s+to|"
    r"я\s+(?:сдам|сделаю|отправлю|пришлю|скину|закончу|принесу|буду))\b"
)
_PREP_TAIL = re.compile(
    r"(?:\bby|\buntil|\btill|\bbefore|\bno\s+later\s+than|\bnot\s+later\s+than|"
    r"\bдо|\bк|\bне\s+позднее|\bне\s+позже|\bпо)\s*$"
)

_STOP = frozenset(
    """a an the this that these those my our your his her their its new next last all any some
    another same is are was were be been being will would shall should must may might can could
    do does did has have had need needs to for on in at by of from with about as if so and or but
    also just please pls plz kindly due deadline submit submitted submission send upload hand turn
    hi hello hey guys everyone everybody folks team dear reminder remember don't dont forget note
    attention important urgent asap today tomorrow tonight yesterday i you we they he she it me us
    them и в во на до к по с со за для что это этот эта эти мой наш ваш все всем всех ребята ребят
    друзья привет здравствуйте нужно надо необходимо должны сдать сдача дедлайн срок напоминаю
    напоминание помним не забудьте забудьте внимание важно срочно пожалуйста плиз сегодня завтра
    послезавтра я мы вы они он она оно а но или да же ли бы then plus
    close closes closed closing expires expire expiry закрывается закроется истекает""".split()
)

# =============================================================================
# Temporal grammars
# =============================================================================
_URL_RE = re.compile(r"(?:https?://|www\.|t\.me/)\S+|\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+", re.I)
_MENTION_RE = re.compile(r"(?<!\w)@[A-Za-z]\w{3,}")

_RE_ISO = re.compile(
    r"(?<![\d.\-])(20\d{2})-(0?[1-9]|1[0-2])-(0?[1-9]|[12]\d|3[01])(?!\d)(?:t(\d{2}):(\d{2}))?"
)
_RE_NUM = re.compile(r"(?<![\w.:/])(\d{1,2})([./])(\d{1,2})(?:\2(\d{4}|\d{2}))?(?!\d|[./]\d|:\d)")
_RE_DASH = re.compile(r"(?<![\w.:/-])(\d{1,2})-(\d{1,2})-(20\d{2})(?!\d)")
_RE_DMY = re.compile(
    r"(?<![\w.:/])(?P<d>\d{1,2})(?:st|nd|rd|th|-?го)?(?:\s+of)?\s*(?P<mon>%s)\b"
    r"(?:[\s,]+(?P<y>20\d{2})(?!\d)(?:\s*г(?:\.|ода)?)?)?" % _MON_ALT
)
_RE_MDY = re.compile(
    r"(?<![\w.:/])(?P<mon>%s)\b\.?\s*(?P<d>\d{1,2})(?:st|nd|rd|th)?(?![\d:])"
    r"(?:\s*[,.]?\s*(?P<y>20\d{2})(?!\d))?" % _MON_ALT
)
_MAY_MODAL = re.compile(
    r"\s+(?:be|not|have|had|has|also|need|attend|come|take|join|use|submit|send|do|get|see|find|"
    r"go|make|require|apply|vary|differ|change|choose|work|try|ask|bring|help|still)\b"
)
_RE_ORD_EN = re.compile(
    r"\b(?:by|on|until|till|before|due|for)\s+(?:the\s+)?(?P<s>(?P<d>\d{1,2})(?:st|nd|rd|th))\b"
    r"(?!\s*(?:of\s+)?(?:%s)\b)"
    r"(?!\s+(?:floor|grade|place|year|row|semester|course|group|class|attempt|time|try))" % _MON_ALT
)
_RE_ORD_RU1 = re.compile(r"\b(?P<s>(?P<d>\d{1,2})(?:-?го)?\s+числа)\b")
_RE_ORD_RU2 = re.compile(r"\b(?:до|к|на|по)\s+(?P<s>(?P<d>\d{1,2})-?го)\b")

_RE_REL_EN = re.compile(
    r"\b(?P<aft>day\s+after\s+tomorrow)\b|\b(?P<tom>tomorrow|tmrw|tmr|2morrow|tomorow)\b|"
    r"\b(?P<tod>today|tonight|tonite)\b|\b(?P<yes>yesterday)\b"
)
_RE_REL_RU = re.compile(
    r"\b(?P<aft>послезавтра(?:шн\w+)?)\b|\b(?P<tom>завтра(?:шн\w+)?)\b|"
    r"\b(?P<tod>сегодня(?:шн\w+)?)\b|\b(?P<yes>вчера(?:шн\w+)?|позавчера)\b"
)
_RE_IN_EN = re.compile(
    r"\b(?:in|within)\s+(?P<n>%s)\s+(?P<u>days?|weeks?|months?)\b"
    r"|\b(?P<n2>%s)\s+(?P<u2>days?|weeks?)\s+from\s+(?:now|today)\b" % (_NUM_EN, _NUM_EN)
)
_RE_IN_RU = re.compile(
    r"\b(?:через|в\s+течени[ие])\s+(?:(?P<n>%s)\s+)?"
    r"(?P<u>день|дня|дней|недел[юиь]|недели|месяц\w*)\b" % _NUM_RU
)

_RE_WD_EN = re.compile(
    r"\b(?:(?P<mod>this|next|last|coming|upcoming)\s+)?(?P<wd>%s)\b"
    % "|".join(sorted(_WD_EN, key=len, reverse=True))
)
_RE_WD_RU = re.compile(
    r"\b(?:(?P<mod>эту|этот|эта|следующ\w+|ближайш\w+|прошл\w+)\s+)?(?P<wd>%s)\b" % _WD_RU_RE
)
_RE_WD_RU_ABBR = re.compile(r"\b(?:до|к|в|на)\s+(?P<wd>пн|вт|ср|чт|пт|сб|вс)\b(?!\.)")
_RECUR = re.compile(r"(?:every|each|кажд\w*|все)\s*$")
_NEXTWEEK_TAIL = re.compile(r"(?:next\s+week|следующей\s+неделе)[\s,]*(?:on\s+|в\s+|во\s+)?$")
_THISWEEK_TAIL = re.compile(r"(?:this\s+week|этой\s+неделе)[\s,]*(?:on\s+|в\s+|во\s+)?$")

_RE_END_EN = re.compile(
    r"\bend\s+of\s+(?:(?P<mod>this|next|the)\s+)?(?P<p>week|month|year|%s)\b" % _MON_ALT
)
_RE_EOX_EN = re.compile(r"\b(?P<p>eow|eom)\b")
_RE_PERIOD_EN = re.compile(r"\b(?P<mod>this|next|coming)\s+(?P<p>week|month)\b")
_RE_END_RU = re.compile(r"\bконц(?:а|е|у)\s+(?P<p>недели|месяца|года|%s)\b" % _MON_ALT)
_RE_PERIOD_RU = re.compile(
    r"\b(?:(?P<mod>этой|следующей|ближайшей)\s+(?P<p>неделе)|(?P<mod2>этом|следующем)\s+(?P<p2>месяце))\b"
)

_RE_TIME = re.compile(
    r"(?<![\w:.])(?P<h>\d{1,2})(?::(?P<m>\d{2})(?::\d{2})?)?"
    r"(?:\s*(?P<ap>(?:am|pm|a\.m\.|p\.m\.)(?![\w])))?(?![\d:])"
)
_RE_DOT_TIME = re.compile(r"(?<![\w:.])(?:at|в|@)\s*(?P<h>\d{1,2})\.(?P<m>\d{2})(?![\d.:])")
_RE_BARE_HOUR = re.compile(
    r"(?<![\w:.])(?:(?:at|в|к|до|by|until|till|before|около|about|around)\s+|@\s*)"
    r"(?P<h>\d{1,2})"
    r"(?P<u>\s*(?:o['’]?clock|h(?![a-z])|ч(?:асов|аса|ас)?(?![\w])))?"
    r"(?P<dp>\s+(?:утра|вечера|дня|ночи))?"
    r"(?![\d:])"
)
_REST_OK = re.compile(
    r"\s*(?:$|[,;!?)\]]|\.(?:\s|$))|\s+(?:today|tonight|tomorrow|tmrw|сегодня|завтра|послезавтра)\b"
)
_REST_BAD = re.compile(r"\s*(?:st\b|nd\b|rd\b|th\b|числа|-?го\b|(?:%s)\b)" % _MON_ALT)
_RE_EOD = re.compile(
    r"\b(?:eod|end\s+of\s+(?:the\s+)?(?:business\s+)?day|close\s+of\s+business|cob)\b"
    r"|\b(?:конц[аеу]\s+дня|конец\s+дня)\b"
)
_RE_NOON = re.compile(r"\b(?:noon|midday|полдень|полудня)\b")
_RE_MIDNIGHT = re.compile(r"\b(?:midnight|полночь|полуночи)\b")

_UNIT_AFTER = re.compile(
    r"\s*(?:%|\$|€|₽|h\b|hrs?\b|hours?\b|mins?\b|minutes?\b|pts?\b|points?\b|kg\b|km\b|cm\b|mm\b|"
    r"мин\b|час\w*|балл\w*|руб\w*|тыс\b|кг\b|км\b|см\b|мм\b|usd\b|eur\b|gb\b|mb\b|x\b)"
)
_AT_TAIL = re.compile(r"(?:\bat|\bв|@)\s*$")
_BLOCK_BEFORE = re.compile(
    r"(?:\b(?:v|ver|version|no|sec|section|ch|chapter|task|problem|ex|exercise|lab|hw|page|pp?|"
    r"part|стр|задание|задача|глава|пункт|п|лаб|лаба|лр|раздел|вариант)\.?\s*|[#§№]\s*)$"
)
_SLASH_OK = re.compile(
    r"(?:\b(?:due|by|until|till|before|on|from|deadline|до|к|на|с|по|дедлайн|срок)\s*[:\-–—]?\s*|"
    r"[:\-–—(,]\s*|^\s*)$"
)
_MERGE_GAP = re.compile(r"[\s,()\[\]]*(?:(?:the|on|in|at|в|во|на)\s+)?")
_RANGE_GAP = re.compile(r"\s*(?:[-–—]|to|until|till|through|thru|до|по)\s*")

_BULLET = re.compile(r"[ \t]*(?:[-–—•*▪●◦·]+|\d{1,2}[.)]|\(\d{1,2}\))[ \t]+")
_SENT_END = re.compile(r"[.!?;]+(?=\s|$)")
_CLAUSE_SEP = re.compile(r"[,;.!?]|\s(?:and|but|while|then|also|plus|и|а|но|затем|потом|еще)\s")

_WORD = re.compile(r"[^\W\d_][\w'’-]*")
_LEFT_WORD = re.compile(r"([^\W\d_][\w'’-]*)[ \t]+$")
_NUM_AFTER = re.compile(r"[ \t]*(?:[#№]\s*\d+[a-zа-я]?|\d+[a-zа-я]?(?![\w:.])|[ivx]{1,4}\b)")
_CONNECTOR = re.compile(r"[ \t]+(?:for|on|in|of|about|по|для|на\s+тему)[ \t]+")
_QUOTE_AFTER = re.compile(r"[ \t]*[«\"“„]([^»\"”“]{2,60})[»\"”]")
_SPACE = re.compile(r"[ \t]+")
_ARTICLE = re.compile(r"(?:the|a|an|этот|эту|эти)[ \t]+")
_RU_ADJ = re.compile(r"(?:ая|яя|ый|ий|ой|ое|ее|ые|ие|ую|юю|ого|его|ых|их|ым|им)$")


# =============================================================================
# Small helpers
# =============================================================================
@dataclass
class _Hit:
    kind: str                 # "date" | "time"
    start: int
    end: int
    value: object             # date | time
    prio: int = 2             # 4 month-name/with-year, 3 numeric/ordinal, 2 relative/weekday, 1 period
    approx: bool = False


@dataclass
class _Seg:
    start: int
    end: int
    sent: int


@dataclass
class _Unit:
    start: int
    end: int
    siblings: List[Tuple[int, int]]      # other clauses of the same sentence
    header: Optional[Tuple[int, int]]    # text before the first deadline line ("Deadlines:")


@dataclass
class _Cues:
    points: float
    penalty: float
    strong: List[Tuple[int, int]]


@dataclass
class _Eval:
    score: float
    confidence: float
    deadline: Optional[Deadline]
    kind: str = "none"       # "noun" | "residual" | "generic"


def _logistic(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x / 1.5))


def _safe_date(y: int, m: int, d: int) -> Optional[date]:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def _add_months(d: date, n: int) -> date:
    y = d.year + (d.month - 1 + n) // 12
    m = (d.month - 1 + n) % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def _end_of_month(y: int, m: int) -> date:
    return date(y, m, calendar.monthrange(y, m)[1])


def _week_end(d: date) -> date:
    return d + timedelta(days=6 - d.weekday())


def _resolve_md(month: int, day: int, today: date) -> Optional[date]:
    cand = _safe_date(today.year, month, day)
    if cand is None:
        return _safe_date(today.year + 1, month, day)
    if (today - cand).days > ROLL_FORWARD_DAYS:
        return _safe_date(today.year + 1, month, day) or cand
    return cand


def _date_from(month: int, day: int, year: Optional[str], today: date) -> Optional[date]:
    if year:
        return _safe_date(int(year), month, day)
    return _resolve_md(month, day, today)


def _next_day_of_month(today: date, day: int) -> Optional[date]:
    base = today.replace(day=1)
    for k in range(0, 4):
        mth = _add_months(base, k)
        d = _safe_date(mth.year, mth.month, day)
        if d and d >= today:
            return d
    return None


def _num(token: Optional[str]) -> int:
    if token is None:
        return 1
    if token.isdigit():
        return int(token)
    return _NUMW.get(token, 1)


def _shift(today: date, n: int, unit: str) -> Optional[date]:
    u = unit.lower()
    if u.startswith(("day", "ден", "дн")):
        return today + timedelta(days=n)
    if u.startswith(("week", "недел")):
        return today + timedelta(weeks=n)
    if u.startswith(("month", "месяц")):
        return _add_months(today, n)
    return None


def _weekday_date(today: date, wd: int, mod: Optional[str]) -> date:
    delta = (wd - today.weekday()) % 7
    if mod == "this":
        return today + timedelta(days=delta)
    if mod == "next":
        monday_next = today - timedelta(days=today.weekday()) + timedelta(days=7)
        return monday_next + timedelta(days=wd)
    if mod == "last":
        back = (today.weekday() - wd) % 7 or 7
        return today - timedelta(days=back)
    return today + timedelta(days=delta or 7)


def _period_end(today: date, p: str, mod: Optional[str]) -> Optional[date]:
    if p in ("week", "недели", "неделе", "eow"):
        base = today + timedelta(days=7) if mod in ("next", "следующей") else today
        return _week_end(base)
    if p in ("month", "месяца", "месяце", "eom"):
        base = _add_months(today.replace(day=1), 1) if mod in ("next", "следующем") else today
        return _end_of_month(base.year, base.month)
    if p in ("year", "года"):
        return date(today.year, 12, 31)
    mon = _MONTHS.get(p)
    if mon:
        cand = _end_of_month(today.year, mon)
        if (today - cand).days > ROLL_FORWARD_DAYS:
            cand = _end_of_month(today.year + 1, mon)
        return cand
    return None


def _normalize(text: str) -> str:
    """Lowercase, ё->е, exotic spaces -> ' ', URLs/mentions/emails blanked. Length-preserving."""
    out = []
    for ch in text:
        low = ch.lower()
        if len(low) != 1:
            low = ch
        if low == "ё":
            low = "е"
        elif low in "   ​":
            low = " "
        out.append(low)
    s = "".join(out)
    blank = lambda m: " " * (m.end() - m.start())  # noqa: E731
    s = _URL_RE.sub(blank, s)
    return _MENTION_RE.sub(blank, s)


def _coerce_datetime(v) -> datetime:
    if v is None:
        return datetime.now()
    if isinstance(v, datetime):
        return v
    if isinstance(v, date):
        return datetime(v.year, v.month, v.day)
    raise TypeError("message_date must be a datetime, a date or None")


def _is_russian(s: str) -> bool:
    cyr = sum(1 for c in s if "а" <= c.lower() <= "я" or c.lower() == "ё")
    lat = sum(1 for c in s if "a" <= c.lower() <= "z")
    return cyr > lat


# =============================================================================
# Temporal entity recognition
# =============================================================================
def _collect_numeric(norm: str, today: date, day_first: bool, hits: List[_Hit]) -> None:
    for m in _RE_ISO.finditer(norm):
        d = _safe_date(int(m[1]), int(m[2]), int(m[3]))
        if d:
            hits.append(_Hit("date", m.start(), m.end(3), d, 4))
            if m[4] is not None:
                hh, mm = int(m[4]), int(m[5])
                if hh < 24 and mm < 60:  # span starts at the "t" separator
                    hits.append(_Hit("time", m.start(4) - 1, m.end(5), time(hh, mm)))

    for m in _RE_DASH.finditer(norm):
        a, b, y = int(m[1]), int(m[2]), int(m[3])
        dy, mo = (a, b) if (day_first or a > 12) else (b, a)
        d = _safe_date(y, mo, dy)
        if d:
            hits.append(_Hit("date", m.start(), m.end(), d, 4))

    for m in _RE_NUM.finditer(norm):
        a, sep, b, yr = int(m[1]), m[2], int(m[3]), m[4]
        s, e = m.start(), m.end()
        if _UNIT_AFTER.match(norm, e):
            continue
        tail = norm[max(0, s - 24):s]
        if sep == "." and a <= 23 and b <= 59 and _AT_TAIL.search(tail):
            continue  # "at 10.30" is a time
        if yr is None:
            if _BLOCK_BEFORE.search(tail):
                continue  # "lab 2.1", "v1.2", "№3.4"
            if sep == "/" and not _SLASH_OK.search(tail):
                continue  # fractions such as "1/2"
        if sep == "/" and a <= 12 < b:
            mo, dy = a, b
        elif a > 12:
            dy, mo = a, b
        elif day_first:
            dy, mo = a, b
        else:
            mo, dy = a, b
        if not (1 <= mo <= 12 and 1 <= dy <= 31):
            continue
        if yr is not None:
            y = int(yr)
            y = y + 2000 if y < 100 else y
            if not 2000 <= y <= 2099:
                continue
            d, prio = _safe_date(y, mo, dy), 4
        else:
            d, prio = _resolve_md(mo, dy, today), 3
        if d:
            hits.append(_Hit("date", s, e, d, prio))


def _collect_month_names(norm: str, today: date, hits: List[_Hit]) -> None:
    for m in _RE_DMY.finditer(norm):
        if m["mon"] == "may" and _MAY_MODAL.match(norm, m.end()):
            continue
        d = _date_from(_MONTHS[m["mon"]], int(m["d"]), m["y"], today)
        if d:
            hits.append(_Hit("date", m.start(), m.end(), d, 4))
    for m in _RE_MDY.finditer(norm):
        d = _date_from(_MONTHS[m["mon"]], int(m["d"]), m["y"], today)
        if d:
            hits.append(_Hit("date", m.start(), m.end(), d, 4))


def _collect_ordinals(norm: str, today: date, hits: List[_Hit]) -> None:
    for rx in (_RE_ORD_EN, _RE_ORD_RU1, _RE_ORD_RU2):
        for m in rx.finditer(norm):
            d = _next_day_of_month(today, int(m["d"]))
            if d:
                s, e = m.span("s")
                hits.append(_Hit("date", s, e, d, 3))


def _collect_relative(norm: str, today: date, hits: List[_Hit]) -> None:
    offsets = {"aft": 2, "tom": 1, "tod": 0, "yes": -1}
    for rx in (_RE_REL_EN, _RE_REL_RU):
        for m in rx.finditer(norm):
            g = m.lastgroup
            off = -2 if (g == "yes" and m[g].startswith("позавчера")) else offsets[g]
            hits.append(_Hit("date", m.start(), m.end(), today + timedelta(days=off), 2))
    for m in _RE_IN_EN.finditer(norm):
        d = _shift(today, _num(m["n"] or m["n2"]), m["u"] or m["u2"])
        if d:
            hits.append(_Hit("date", m.start(), m.end(), d, 2))
    for m in _RE_IN_RU.finditer(norm):
        d = _shift(today, _num(m["n"]), m["u"])
        if d:
            hits.append(_Hit("date", m.start(), m.end(), d, 2))


def _collect_weekdays(norm: str, today: date, hits: List[_Hit]) -> None:
    def context_mod(pos: int, mod: Optional[str]) -> Optional[str]:
        tail = norm[max(0, pos - 30):pos]
        if _NEXTWEEK_TAIL.search(tail):
            return "next"
        if _THISWEEK_TAIL.search(tail):
            return "this"
        return mod

    en_mod = {"this": "this", "next": "next", "last": "last"}
    for m in _RE_WD_EN.finditer(norm):
        if _RECUR.search(norm, max(0, m.start() - 12), m.start()):
            continue
        mod = context_mod(m.start(), en_mod.get(m["mod"] or ""))
        hits.append(_Hit("date", m.start(), m.end(), _weekday_date(today, _WD_EN[m["wd"]], mod), 2))

    for m in _RE_WD_RU.finditer(norm):
        word = m["wd"]
        if word == "среде" and not re.search(r"(?:^|\s)к\s+$", norm[max(0, m.start("wd") - 6):m.start("wd")]):
            continue  # "в среде" = "in the environment"
        if _RECUR.search(norm, max(0, m.start() - 12), m.start()):
            continue
        wd = next(i for p, i in _WD_RU_PREFIX if word.startswith(p))
        raw = m["mod"] or ""
        mod = "this" if raw.startswith(("эт",)) else "next" if raw.startswith("следующ") else \
            "last" if raw.startswith("прошл") else None
        mod = context_mod(m.start(), mod)
        hits.append(_Hit("date", m.start(), m.end(), _weekday_date(today, wd, mod), 2))

    for m in _RE_WD_RU_ABBR.finditer(norm):
        hits.append(_Hit("date", m.start("wd"), m.end("wd"),
                         _weekday_date(today, _WD_RU_ABBR[m["wd"]], None), 2))


def _collect_periods(norm: str, today: date, hits: List[_Hit]) -> None:
    def add(m, p, mod):
        d = _period_end(today, p, mod)
        if d:
            hits.append(_Hit("date", m.start(), m.end(), d, 1, approx=True))

    for m in _RE_END_EN.finditer(norm):
        add(m, m["p"], m["mod"])
    for m in _RE_EOX_EN.finditer(norm):
        add(m, m["p"], None)
    for m in _RE_PERIOD_EN.finditer(norm):
        add(m, m["p"], m["mod"])
    for m in _RE_END_RU.finditer(norm):
        add(m, m["p"], None)
    for m in _RE_PERIOD_RU.finditer(norm):
        if m["p"]:
            add(m, m["p"], m["mod"])
        else:
            add(m, m["p2"], m["mod2"])


def _collect_times(norm: str, hits: List[_Hit]) -> None:
    for m in _RE_TIME.finditer(norm):
        h, mi, ap = int(m["h"]), m["m"], m["ap"]
        if mi is None and ap is None:
            continue
        mi = int(mi) if mi is not None else 0
        if mi > 59:
            continue
        if ap:
            if not 1 <= h <= 12:
                continue
            h = (h % 12) + (12 if ap.startswith("p") else 0)
        elif h > 23:
            continue
        hits.append(_Hit("time", m.start(), m.end(), time(h, mi)))

    for m in _RE_DOT_TIME.finditer(norm):
        h, mi = int(m["h"]), int(m["m"])
        if h < 24 and mi < 60:
            hits.append(_Hit("time", m.start("h"), m.end(), time(h, mi)))

    for m in _RE_BARE_HOUR.finditer(norm):
        h = int(m["h"])
        if not 0 <= h <= 24:
            continue
        marker = bool(m["u"] or m["dp"])
        if not marker and not _REST_OK.match(norm, m.end()):
            continue
        if _REST_BAD.match(norm, m.end()):
            continue
        dp = m["dp"].strip() if m["dp"] else None
        if dp == "утра":
            hh = 0 if h == 12 else h
        elif dp == "дня":
            hh = h if h >= 12 else h + 12
        elif dp == "вечера":
            hh = h + 12 if h < 12 else h
        elif dp == "ночи":
            hh = 0 if h == 12 else (h + 12 if 6 <= h < 12 else h)
        else:
            hh = h + 12 if 1 <= h <= 6 else h
        hits.append(_Hit("time", m.start("h"), m.end(), time(hh % 24, 0)))

    for m in _RE_EOD.finditer(norm):
        txt = m.group()
        hits.append(_Hit("time", m.start(), m.end(),
                         time(17, 0) if ("business" in txt or txt == "cob") else time(23, 59)))
    for m in _RE_NOON.finditer(norm):
        hits.append(_Hit("time", m.start(), m.end(), time(12, 0)))
    for m in _RE_MIDNIGHT.finditer(norm):
        hits.append(_Hit("time", m.start(), m.end(), time(23, 59)))


def _resolve_overlaps(hits: List[_Hit]) -> List[_Hit]:
    kept: List[_Hit] = []
    for h in sorted(hits, key=lambda x: (-(x.end - x.start), x.start)):
        if all(h.end <= k.start or h.start >= k.end for k in kept):
            kept.append(h)
    return sorted(kept, key=lambda x: x.start)


def _merge_adjacent_dates(norm: str, hits: List[_Hit]) -> List[_Hit]:
    out: List[_Hit] = []
    for h in hits:
        if out and out[-1].kind == "date" and h.kind == "date":
            a = out[-1]
            gap = norm[a.end:h.start]
            if _RANGE_GAP.fullmatch(gap):  # "10-12 Dec", "Mon to Wed": the end of a range is the deadline
                keep = h if h.value >= a.value else a
            elif _MERGE_GAP.fullmatch(gap) and (a.value == h.value or a.prio != h.prio):
                keep = h if h.prio > a.prio else a  # "Friday, Dec 12" -> Dec 12
            else:
                out.append(h)
                continue
            out[-1] = _Hit("date", a.start, h.end, keep.value, max(a.prio, h.prio), keep.approx)
            continue
        out.append(h)
    return out


def _find_temporal(norm: str, today: date, day_first: bool) -> List[_Hit]:
    hits: List[_Hit] = []
    _collect_numeric(norm, today, day_first, hits)
    _collect_month_names(norm, today, hits)
    _collect_ordinals(norm, today, hits)
    _collect_relative(norm, today, hits)
    _collect_weekdays(norm, today, hits)
    _collect_periods(norm, today, hits)
    _collect_times(norm, hits)
    return _merge_adjacent_dates(norm, _resolve_overlaps(hits))


# =============================================================================
# Segmentation
# =============================================================================
def _trim(norm: str, s: int, e: int) -> Tuple[int, int]:
    while s < e and norm[s].isspace():
        s += 1
    while e > s and norm[e - 1].isspace():
        e -= 1
    return s, e


def _segment(text: str, norm: str, hits: List[_Hit]) -> List[_Seg]:
    raw: List[Tuple[int, int, int]] = []
    sent = 0
    for lm in re.finditer(r"[^\n]+", norm):
        ls, le = lm.span()
        b = _BULLET.match(norm, ls, le)
        if b:
            ls = b.end()
        cur = ls
        for m in _SENT_END.finditer(norm, ls, le):
            if any(h.start <= m.start() < h.end for h in hits):
                continue
            if m.group().endswith(".") and not re.search(r"[!?;]", m.group()):
                w = re.search(r"([^\W\d_]+)$", norm[ls:m.start()])
                if w and w.group(1) in _ABBR:
                    continue
                if text[m.end():le].lstrip()[:1].islower():  # original case: "e.g. foo" continues
                    continue
            raw.append((cur, m.end(), sent))
            sent += 1
            cur = m.end()
        raw.append((cur, le, sent))
        sent += 1

    segs: List[_Seg] = []
    for s, e, sid in raw:
        s, e = _trim(norm, s, e)
        if s < e and re.search(r"\w", norm[s:e]):
            segs.append(_Seg(s, e, sid))

    out: List[_Seg] = []
    for sg in segs:  # split "A due Fri, B due Mon" into clauses
        dh = [h for h in hits if h.kind == "date" and sg.start <= h.start < sg.end]
        cuts = []
        for a, b in zip(dh, dh[1:]):
            m = _CLAUSE_SEP.search(norm, a.end, b.start)
            if m:
                cuts.append((m.start(), m.end()))
        pos = sg.start
        for cs, ce in cuts:
            out.append(_Seg(pos, cs, sg.sent))
            pos = ce
        out.append(_Seg(pos, sg.end, sg.sent))

    final: List[_Seg] = []
    for sg in out:
        s, e = _trim(norm, sg.start, sg.end)
        if s < e and re.search(r"\w", norm[s:e]):
            final.append(_Seg(s, e, sg.sent))
    return final


# =============================================================================
# Cue scoring
# =============================================================================
def _negated(norm: str, pos: int) -> bool:
    return bool(_NEG_BEFORE.search(norm[max(0, pos - 25):pos]))


def _cues(norm: str, s: int, e: int) -> _Cues:
    strong = [m.span() for m in _STRONG.finditer(norm, s, e)]
    n2_spans: List[Tuple[int, int]] = []
    n1 = 0
    negated = False
    for m in _NOUN2_RE.finditer(norm, s, e):
        if _negated(norm, m.start()):
            negated = True
        else:
            n2_spans.append(m.span())
    for m in _NOUN1_RE.finditer(norm, s, e):
        if any(m.start() < b and m.end() > a for a, b in n2_spans):
            continue
        if _negated(norm, m.start()):
            negated = True
        else:
            n1 += 1
    n2 = len(n2_spans)

    pts = 0.0
    if strong:
        pts += 3.0 + min(1.0, 0.5 * (len(strong) - 1))
    if n2 or n1:
        pts += (2.0 if n2 else 1.5) + min(1.0, 0.5 * (n2 + n1 - 1))
    if _ACTION.search(norm, s, e):
        pts += 1.5
    if _REMIND.search(norm, s, e):
        pts += 1.0
    resched = bool(_RESCHEDULE.search(norm, s, e))
    if resched:
        pts += 1.0

    pen = 0.0
    if not strong and _SOCIAL.search(norm, s, e):
        pen += 2.0
    if "?" in norm[s:e]:
        pen += 1.5
    if _PAST.search(norm, s, e):
        pen += 2.0
    if _FIRST_PERSON.search(norm, s, e):
        pen += 1.5
    if not resched and (negated or _CANCEL.search(norm, s, e)):
        pen += 4.0
    return _Cues(min(pts, 9.0), pen, strong)


def _prep_before(norm: str, hit: Optional[_Hit]) -> bool:
    return hit is not None and bool(_PREP_TAIL.search(norm, max(0, hit.start - 24), hit.start))


def _pick_date(norm: str, dates: List[_Hit], strong: List[Tuple[int, int]], today: date) -> _Hit:
    def key(h: _Hit):
        k = h.prio
        if _prep_before(norm, h):
            k += 3
        if any(0 <= h.start - e <= 30 or 0 <= s - h.end <= 30 for s, e in strong):
            k += 2
        if h.value < today:
            k -= 4
        return (k, h.value)

    return max(dates, key=key)


def _pick_time(norm: str, times: List[_Hit], anchor: Optional[_Hit]) -> _Hit:
    if anchor is None:
        pref = [t for t in times if _prep_before(norm, t)]
        return (pref or times)[0]
    return min(times, key=lambda t: (abs(t.start - anchor.start), t.start))


# =============================================================================
# Title / description
# =============================================================================
def _is_stop(word: str) -> bool:
    return word.lower().replace("’", "'") in _STOP


def _content_tokens(text: str, start: int, end: int, removed: List[Tuple[int, int]]) -> List[Tuple[int, int]]:
    """Spans of meaningful tokens in text[start:end] once `removed` spans are blanked out."""
    chars = list(text[start:end])
    for s, e in removed:
        for i in range(max(s, start) - start, min(e, end) - start):
            chars[i] = "\0"
    body = "".join(chars)
    toks = []
    for m in re.finditer(r"[^\s\0]+", body):
        tok = m.group()
        core = tok.strip(".,;:!?()[]{}«»\"'“”„—–-*_").lower()
        if not core or not any(c.isalnum() for c in core) or tok.startswith("@") or _is_stop(core):
            continue
        toks.append((start + m.start(), start + m.end()))
    return toks


def _clean_description(raw: str) -> str:
    lines = []
    for ln in raw.splitlines():
        ln = re.sub(r"^[ \t]*(?:[-–—•*▪●◦·]+|\d{1,2}[.)])[ \t]+", "", ln).strip()
        lines.append(ln)
    s = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    if len(s) > MAX_DESCRIPTION_LEN:
        s = s[:MAX_DESCRIPTION_LEN].rsplit(" ", 1)[0].rstrip() + "…"
    return s


# =============================================================================
# Extractor
# =============================================================================
class DeadlineExtractor:
    def __init__(self, threshold: float = DEFAULT_THRESHOLD, day_first: bool = True,
                 max_text_len: int = MAX_TEXT_LEN):
        self.threshold = threshold
        self.day_first = day_first
        self.max_text_len = max_text_len

    # ------------------------------------------------------------------ API
    def extract(self, text: str, message_date=None) -> ExtractionResult:
        if not isinstance(text, str) or not text.strip():
            return ExtractionResult(False, 0.0, [])
        text = text[: self.max_text_len]
        ref = _coerce_datetime(message_date)
        today, now_t = ref.date(), ref.time()

        norm = _normalize(text)
        hits = _find_temporal(norm, today, self.day_first)
        segs = _segment(text, norm, hits)
        anchors = [i for i, sg in enumerate(segs)
                   if any(h.kind == "date" and sg.start <= h.start < sg.end for h in hits)]
        units = self._build_units(norm, segs, anchors)

        best = 0.0
        built: List[_Eval] = []
        for u in units:
            ev = self._evaluate(text, norm, hits, u, today, now_t)
            best = max(best, ev.confidence)
            if ev.deadline is not None:
                built.append(ev)

        kept = self._dedupe(built)
        if kept:
            return ExtractionResult(True, round(max(d.confidence for d in kept), 3), kept)
        return ExtractionResult(False, round(min(best, 0.499), 3), [])

    # ------------------------------------------------------------- internals
    @staticmethod
    def _build_units(norm: str, segs: List[_Seg], anchors: List[int]) -> List[_Unit]:
        # A line ending with ":" that precedes the real deadline lines is a list header
        # ("Homework this week:"), context for the items below it, not a deadline itself.
        while len(anchors) > 1 and norm[segs[anchors[0]].start:segs[anchors[0]].end].rstrip().endswith(":"):
            anchors = anchors[1:]
        if len(anchors) < 2:
            return [_Unit(0, len(norm), [], None)]
        first = segs[anchors[0]].start
        units = []
        for k, i in enumerate(anchors):
            s = segs[i].start
            e = segs[anchors[k + 1]].start if k + 1 < len(anchors) else len(norm)
            sib = [(segs[j].start, segs[j].end) for j in anchors
                   if j != i and segs[j].sent == segs[i].sent]
            units.append(_Unit(s, e, sib, (0, first)))
        return units

    def _evaluate(self, text: str, norm: str, hits: List[_Hit], unit: _Unit,
                  today: date, now_t: time) -> _Eval:
        us, ue = unit.start, unit.end
        uh = [h for h in hits if us <= h.start < ue]
        dates = [h for h in uh if h.kind == "date"]
        times = [h for h in uh if h.kind == "time"]

        cues = _cues(norm, us, ue)
        head = _cues(norm, *unit.header).points if unit.header and unit.header[1] > unit.header[0] else 0.0
        sib = sum(_cues(norm, cs, ce).points for cs, ce in unit.siblings if ce > cs)
        base = (cues.points + HEADER_WEIGHT * min(head, 6.0)
                + SIBLING_WEIGHT * min(sib, 6.0) - cues.penalty)

        if not dates and not times:
            return _Eval(base, min(0.49, _logistic(base - self.threshold)), None)

        c_date = _pick_date(norm, dates, cues.strong, today) if dates else None
        c_time = _pick_time(norm, times, c_date) if times else None

        score = base
        if c_date is not None:
            d_val, approx = c_date.value, c_date.approx
            score += 1.0 if approx else 1.5
            if d_val < today:
                score -= 3.5
        else:
            t = c_time.value
            d_val = today if t > now_t else today + timedelta(days=1)
            approx = True
            score += 0.8
        if c_time is not None:
            score += 0.5
        if _prep_before(norm, c_date) or _prep_before(norm, c_time):
            score += 1.0

        conf = _logistic(score - self.threshold)
        if score < self.threshold:
            return _Eval(score, conf, None)

        title, title_span, kind = self._title(text, norm, hits, unit, uh, cues)
        generic = kind == "generic"

        removed = [(h.start, h.end) for h in uh] + list(cues.strong)
        if title_span:
            removed.append(title_span)
        if unit.header is None:
            desc_span = (0, len(text))
        else:
            desc_span = (us, ue)
        description = ""
        if _content_tokens(text, desc_span[0], desc_span[1], removed):
            description = _clean_description(text[desc_span[0]:desc_span[1]])

        ents: List[Entity] = []
        if c_date is not None:
            ents.append(Entity("DATE", text[c_date.start:c_date.end], c_date.start, c_date.end))
        if c_time is not None:
            ents.append(Entity("TIME", text[c_time.start:c_time.end], c_time.start, c_time.end))
        if title_span and not generic:
            ents.append(Entity("TASK", text[title_span[0]:title_span[1]], title_span[0], title_span[1]))
        for s, e in cues.strong:
            ents.append(Entity("CUE", text[s:e], s, e))
        ents.sort(key=lambda x: (x.start, x.end))

        dl = Deadline(
            title=title,
            description=description,
            submission_date=d_val.isoformat(),
            time=c_time.value.strftime("%H:%M") if c_time is not None else None,
            date_is_approximate=approx,
            confidence=round(conf, 3),
            entities=ents,
        )
        return _Eval(score, conf, dl, kind)

    # ---- title ---------------------------------------------------------
    def _title(self, text: str, norm: str, hits: List[_Hit], unit: _Unit, uh: List[_Hit],
               cues: _Cues):
        us, ue = unit.start, unit.end

        def blocked(s: int, e: int) -> bool:
            return any(s < h.end and e > h.start for h in hits) or \
                any(s < ce and e > cs for cs, ce in cues.strong)

        np_ = self._noun_phrase(text, norm, us, ue, blocked)
        if np_:
            return self._tidy(text[np_[0]:np_[1]]), np_, "noun"

        removed = [(h.start, h.end) for h in uh] + list(cues.strong)
        toks = _content_tokens(text, us, ue, removed)
        residual = None
        if toks:
            picked = [toks[0]]
            for t in toks[1:8]:
                gap = text[picked[-1][1]:t[0]]
                if "\n" in gap or any(s < t[0] and e > picked[-1][1] for s, e in removed):
                    break
                picked.append(t)
            residual = (picked[0][0], picked[-1][1])

        header_np = None
        if unit.header and unit.header[1] > unit.header[0]:
            header_np = self._noun_phrase(text, norm, unit.header[0], unit.header[1], blocked)
        resched = bool(_RESCHEDULE.search(norm, us, ue))  # "Prof moved the deadline to Mon": no real title

        if residual and header_np:
            title = "%s: %s" % (self._tidy(text[header_np[0]:header_np[1]]),
                                self._tidy(text[residual[0]:residual[1]]))
            return title, residual, "noun"
        if residual and not resched:
            return self._tidy(text[residual[0]:residual[1]]), residual, "residual"
        if header_np:
            return self._tidy(text[header_np[0]:header_np[1]]), None, "noun"
        return ("Дедлайн" if _is_russian(text[us:ue] or text) else "Deadline"), None, "generic"

    @staticmethod
    def _tidy(s: str) -> str:
        s = re.sub(r"\s+", " ", s).strip(" \t,;:-–—.!?")
        return s[:1].upper() + s[1:] if s else s

    def _noun_phrase(self, text: str, norm: str, lo: int, hi: int, blocked) -> Optional[Tuple[int, int]]:
        for m in _NOUN_RE.finditer(norm, lo, hi):
            if _negated(norm, m.start()) or blocked(m.start(), m.end()):
                continue
            s = self._extend_left(norm, m.start(), lo, blocked)
            e = self._extend_right(norm, m.end(), hi, blocked)
            q = _QUOTE_AFTER.match(text, e, hi)
            if q:
                e = q.end()
            return s, e
        return None

    @staticmethod
    def _extend_left(norm: str, pos: int, lo: int, blocked) -> int:
        """Pull in up to two modifiers on the left ("final project", "Physics lab report").
        Russian modifiers must look like adjectives so that verbs ("сделал ДЗ") are not absorbed."""
        start = pos
        for _ in range(2):
            m = _LEFT_WORD.search(norm, lo, start)
            if not m or _is_stop(m.group(1)) or blocked(m.start(1), m.end(1)):
                break
            w = m.group(1)
            if re.search(r"[а-я]", w) and not _RU_ADJ.search(w):
                break
            start = m.start(1)
        return start

    @staticmethod
    def _extend_right(norm: str, pos: int, hi: int, blocked) -> int:
        end = pos
        while True:  # "final project", "lab report"
            m = _NEXT_NOUN.match(norm, end, hi)
            if not m or blocked(m.start(), m.end()):
                break
            end = m.end()
        m = _NUM_AFTER.match(norm, end, hi)  # "lab 3", "homework #4", "ДЗ №5"
        if m and not blocked(m.start(), m.end()) and not _REST_BAD.match(norm, m.end()):
            end = m.end()
        m = _CONNECTOR.match(norm, end, hi)  # "for physics", "по математике"
        if m:
            j, words, new_end = m.end(), 0, end
            art = _ARTICLE.match(norm, j, hi)
            if art:
                j = art.end()
            while words < 3:
                w = _WORD.match(norm, j, hi)
                if not w or _is_stop(w.group()) or blocked(w.start(), w.end()):
                    break
                new_end, j, words = w.end(), w.end(), words + 1
                sp = _SPACE.match(norm, j, hi)
                if not sp:
                    break
                j = sp.end()
            end = new_end
        return end

    # ---- de-duplication --------------------------------------------------
    @staticmethod
    def _dedupe(evals: List[_Eval]) -> List[Deadline]:
        """Merge restatements of one deadline ("Report due Fri. Friday 18:00 sharp!")."""
        kept: List[_Eval] = []
        for ev in evals:
            d = ev.deadline
            dup = False
            for k in kept:
                kd = k.deadline
                if kd.submission_date != d.submission_date:
                    continue
                if not (kd.time == d.time or kd.time is None or d.time is None):
                    continue
                restates = (kd.title.lower() == d.title.lower()
                            or ev.kind == "generic"
                            or (ev.kind == "residual" and k.kind == "noun"))
                if restates:
                    dup = True
                    if kd.time is None and d.time is not None:  # keep the more precise time
                        kd.time = d.time
                        kd.entities.extend(e for e in d.entities if e.label == "TIME")
                        kd.entities.sort(key=lambda x: (x.start, x.end))
                    break
            if not dup:
                kept.append(ev)
        return [k.deadline for k in kept]


_DEFAULT = DeadlineExtractor()


def extract(text: str, message_date=None, *, threshold: Optional[float] = None,
            day_first: Optional[bool] = None) -> ExtractionResult:
    """Convenience wrapper around DeadlineExtractor.extract (see module docstring)."""
    if threshold is None and day_first is None:
        return _DEFAULT.extract(text, message_date)
    ex = DeadlineExtractor(
        threshold=DEFAULT_THRESHOLD if threshold is None else threshold,
        day_first=True if day_first is None else day_first,
    )
    return ex.extract(text, message_date)


# =============================================================================
# CLI
# =============================================================================
def _main(argv: List[str]) -> int:
    now = None
    args = []
    it = iter(argv)
    for a in it:
        if a == "--now":
            now = datetime.fromisoformat(next(it))
        else:
            args.append(a)
    text = " ".join(args) if args else sys.stdin.read()
    print(extract(text, now).to_json(indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))

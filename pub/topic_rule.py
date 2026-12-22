"""v0064 «Тема страницы 70–80%» (11.12, ТЗ Кирилла на неделю 12–18.12, владелец: «Да, всё по плану»).

Правило темы:
- Нишевые страницы (спорт, кухня/напитки, хоррор, privatehoroscope, кино, DJ, стройка, обвалы, анестезия): не меньше 75% постов строго
  по теме, остальное — только смежные темы страницы (у спорта: тело, восстановление и быт атлетов, а не отношения и пары).
- Общие страницы (изначально «обо всём»): общий контент можно — список GENERAL, фиксируем его здесь.
- Без провокаций на стереотипах про пол, расу и т. п. («машины для женщин», «женщина за рулём снесла…»).
- Кино, DJ, кулинария/напитки, спорт: никакой психологии и отношений.

classify(acc, cover, caption) → ("on" | "adjacent" | "off" | "ban", причина). Проверка по словам обложки и подписи — грубая, но бесплатная;
в сомнительных случаях пост считается смежным (а не «по теме»), чтобы доля темы не завышалась.
"""
import re

GENERAL = {"coverededit"}          # мем-страница «HUMOR | CHILL | CRAZY» — общий контент разрешён
SHARE_ON = 0.75                     # доля «строго по теме» среди последних WINDOW постов нишевой страницы
WINDOW = 4                          # 1 смежный из 4 подряд = 75%

R = lambda s: re.compile(s, re.I)

# Отношения/пары/секс — запрещены на спорте, кино, DJ, кухне, напитках, стройке, обвалах, хорроре.
RELATIONS = R(r"\b(COUPLES?|PARTNERS?|DATING|DATES?\b|FIRST DATE|WIFE|WIVES|HUSBANDS?|GIRLFRIENDS?|BOYFRIENDS?|INTIMA\w*|ATTRACTION|ATTRACTIVE|"
              r"CHEMISTRY|ROMAN\w*|MARRIAGE|MARRIED|DIVORCE\w*|S\*?E?X\w*|KISS\w*|CRUSH|FLIRT\w*|CHEAT\w*|LOVERS?|SEDUC\w*|DESIRE)\b")
PSYCH = R(r"\b(PSYCHOLOG\w*|PERSONALITY|INTROVERT\w*|EXTROVERT\w*|ANXIETY|TRAUMA\w*|NARCISS\w*|TOXIC|RED FLAGS?|LOVE LANGUAGE\w*|ATTACHMENT STYLE)\b")
# Стереотипы о поле/расе: «для женщин», «женщины за рулём», «мужчины vs женщины», расы/национальности как свойство.
STEREO = R(r"\b(FOR WOMEN|WOMEN DRIVERS?|WOMAN DRIVER|LADY DRIVERS?|GIRLS? CAN'?T|WOMEN CAN'?T|MEN VS\.? WOMEN|WOMEN VS\.? MEN|"
           r"BECAUSE (SHE|HE)'?S A (WOMAN|MAN|GIRL)|ASIANS?|AFRICANS?|BLACK PEOPLE|WHITE PEOPLE|MEXICANS?)\b")
SHE = R(r"\b(SHE|HER|WOMAN|WOMEN|LADY|LADIES|GIRLS?|WIFE|GRANDMA|MOM|MOTHER)\b")

ON = {
    "americanfootballfights": R(r"\b(NFL|FOOTBALL|SUPER ?BOWL|GRIDIRON|QUARTERBACK|QB|TOUCHDOWN|LINEBACKER|RECEIVER|LOCKER ROOM|SIDELINE|REFS?|REFEREE|"
                                r"PATRIOTS|COWBOYS|RAIDERS|STEELERS|PACKERS|EAGLES|CHIEFS|BEARS|GIANTS|JETS|49ERS|BRONCOS|RAVENS|BRADY|MAHOMES|COACH\w*|"
                                r"HITS?|BRAWLS?|FIGHTS?|FINE[SD]?|EJECT\w*|PLAYOFFS?|STADIUM|HELMET\w*|TACKLE\w*|FUMBLE\w*|DRAFT)\b"),
    "basketballmomentsus": R(r"\b(NBA|BASKETBALL|HOOPS?|DUNK\w*|JERSEY\w*|PLAYOFFS?|FINALS|LAKERS|CELTICS|BULLS|KNICKS|WARRIORS|JORDAN|LEBRON|KOBE|CURRY|"
                             r"SHAQ\w*|COURT|COACH\w*|REFS?|BUZZER|THREE[- ]POINT\w*|MVP|DRAFT|ROOKIE\w*|UPSETS?)\b"),
    "wrestlingmomentsus": R(r"\b(WRESTL\w*|WWE|WWF|WCW|ECW|AEW|RAW|SMACKDOWN|WRESTLEMANIA|RING|TITLE|BELT|PROMO|KAYFABE|MATCH\w*|UNDERTAKER|"
                            r"HULK|ROCK|CENA|AUSTIN|FLAIR|MCMAHON|SUPLEX|CHOKESLAM|HEEL|FACE TURN)\b"),
    "rockclimbermoments": R(r"\b(CLIMB\w*|EL CAPITAN|YOSEMITE|EVEREST|BOULDER\w*|ROPES?|BELAY\w*|SUMMIT\w*|CLIFFS?|WALLS?|ROUTES?|FREE SOLO|HONNOLD|"
                            r"GRIP|CRAG\w*|ASCENT\w*|MOUNTAIN\w*|PEAKS?|FLOORS?|SKYSCRAPER|LEDGE)\b"),
    "rocksfalls": R(r"\b(ROCKS?|ROCKFALLS?|LANDSLIDES?|SLIDES?|AVALANCHE\w*|COLLAPSE\w*|CLIFFS?|MOUNTAIN\w*|VALLEYS?|GLACI\w*|FLOODS?|EARTH\w*|QUAKE\w*|"
                    r"SINKHOLES?|VOLCAN\w*|ERUPT\w*|TOWNS? SWALLOWED|BURIED|BOULDERS?|CANYON\w*|DAM|KM3|TONS?)\b"),
    "djtransitionsworlds": R(r"\b(DJS?|CLUBS?|FESTIVALS?|TRANSITIONS?|SETS?|TRACKS?|DROPS?|BOOTH|RAVES?|TECHNO|HOUSE|EDM|BEATS?|MIX\w*|TURNTABL\w*|VINYL|"
                             r"NIGHTLIFE|DANCEFLOOR|TOMORROWLAND|IBIZA|BERGHAIN|AVICII|TIESTO|GUETTA|SKRILLEX|DAFT PUNK|CALVIN HARRIS|MUSIC|REMIX\w*|SAMPLES?)\b"),
    "cookskillchief": R(r"\b(KITCHEN\w*|CHEFS?|COOK\w*|FOODS?|DISH\w*|RECIPES?|SPICES?|SALT|KNIFE|KNIVES|RESTAURANT\w*|CAFES?|COFFEE|GROCER\w*|"
                        r"MARGARINE|BUTTER|BREAD|MEAT|SAUCE\w*|INGREDIENT\w*|MENU\w*|FLAVOU?R\w*|MEALS?|DINER\w*|PASTA|PIZZA|CHEESE)\b"),
    "foodservicecrash": R(r"\b(RESTAURANT\w*|WAITER\w*|WAITRESS\w*|SERVERS?|KITCHEN\w*|CHEFS?|DISH\w*|FOODS?|DELIVERY|ORDERS?|DINERS?|MENU\w*|"
                          r"TIPS?|CUSTOMERS?|FAST ?FOOD|DRIVE-?THRU|MCDONALD\w*|BURGERS?|PIZZA|CAKES?|SPILL\w*|BLOOPERS?|STUNTS?)\b"),
    "firstandlastdrink": R(r"\b(DRINK\w*|BARS?|BARTENDER\w*|ALCOHOL|BEERS?|WINES?|WHISK(E)?Y|VODKA|RUM|GIN|TEQUILA|COCKTAILS?|SHOTS?|PUBS?|HANGOVER\w*|"
                           r"NIGHTCAPS?|LAST CALLS?|PROHIBITION|BREWER\w*|SALOON\w*|BOOZE|DRUNK\w*|SIP\w*|LIQUOR|IQ)\b"),
    "monstrousmovies": R(r"\b(HORROR|MOVIES?|FILMS?|MONSTERS?|CREATURES?|PROPS?|DIRECTORS?|SCENES?|SCREAM\w*|SLASHER\w*|ZOMBIES?|VAMPIRES?|DRACULA|"
                         r"FRANKENSTEIN|GODZILLA|ALIEN|EXORCIST|CONJURING|SHINING|HALLOWEEN|SAW|CULT|CAST|SET|STUDIOS?|SFX|MAKEUP)\b"),
    "spottedhollywood": R(r"\b(HOLLYWOOD|MOVIES?|FILMS?|SITCOMS?|SHOWS?|STARS?|ACTORS?|ACTRESS\w*|CAST|SETS?|SCENES?|OSCARS?|DIRECTORS?|STUDIOS?|"
                          r"SCARY MOVIE|ANCHORMAN|FRIENDS|SEINFELD|HIMYM|SLAP BET|CELEBRIT\w*|PREMIERE|\(\d{4}\))\b"),
    "privatehoroscope": R(r"\b(ZODIAC|SIGNS?|ARIES|TAURUS|GEMINI|CANCER|LEO|VIRGO|LIBRA|SCORPIO|SAGITTARIUS|CAPRICORN|AQUARIUS|PISCES|ASTRO\w*|"
                          r"HOROSCOPE\w*|MERCURY|RETROGRADE|MOON|PLANETS?)\b"),
    "dangerconstruction": R(r"\b(CONSTRUCT\w*|BUILD\w*|BUILDERS?|SITES?|SKYSCRAPER\w*|SCAFFOLD\w*|CRANES?|BRIDGES?|TUNNEL\w*|SUBWAY\w*|FOUNDATION\w*|"
                            r"CONCRETE|STEEL|OSHA|WORKERS?|HARD ?HATS?|COLLAPSE\w*|TOWERS?|DAMS?|DEMOLITION|EXCAVAT\w*)\b"),
    "anesthesiareactiontopeople": R(r"\b(ANESTHESIA|ANAESTHESIA|SURGERY|SURGEONS?|SURGICAL|PATIENTS?|HOSPITAL\w*|DOCTORS?|NURSES?|WOKE UP|WAKING|"
                                    r"OPERATING|SEDAT\w*|LAUGHING GAS|ETHER|UNCONSCIOUS|ACCENTS?|MEDICAL|DENTIST\w*|RECOVERY ROOM)\b"),
    "womandrivings": R(r"\b(CARS?|DRIV\w*|ROADS?|STREETS?|TRAFFIC|PARKING|PARK\w*|HIGHWAYS?|LICEN[CS]E\w*|CRASH\w*|WHEEL|SPEED\w*|TICKETS?|"
                       r"VEHICLES?|TRUCKS?|GARAGE|INTERSECTION\w*|ROUNDABOUT\w*|DMV|SEATBELT\w*|AUTO\w*)\b"),
}

# Смежное: что можно в 20–25% постов (для справки писателю и в отчёт). Отношения/пары сюда не входят нигде, кроме гороскопа и общих страниц.
ADJACENT = {
    "americanfootballfights": "athlete body, recovery, injuries, training, game-day life of players",
    "basketballmomentsus": "athlete body, recovery, injuries, training, players' daily life",
    "wrestlingmomentsus": "wrestlers' body, injuries, recovery, life on the road",
    "rockclimbermoments": "climbers' body, grip, fear, recovery, mountain life",
    "rocksfalls": "weather extremes, volcanoes, floods, geology wonders",
    "djtransitionsworlds": "music history, famous tracks and artists, club culture, festivals",
    "cookskillchief": "food history, restaurants, kitchen tools, famous dishes",
    "foodservicecrash": "kitchen life, restaurant history, famous dishes",
    "firstandlastdrink": "bar history, famous bars, drinking culture",
    "monstrousmovies": "dark history behind films, creepy real places used on set, true crime that inspired films",
    "spottedhollywood": "TV, music stars, film history",
    "privatehoroscope": "astrology, moon, planets, love and personality BY SIGN",
    "dangerconstruction": "engineering wonders, disasters of structures, workers' life",
    "anesthesiareactiontopeople": "hospital moments, medicine history, surgery oddities",
    "womandrivings": "car culture, road rules, famous cars and roads (no gender jokes)",
}

NO_RELATIONS = set(ON) - {"privatehoroscope"} - GENERAL


# Editorial experiment. Existing untagged posts and other channels keep v0064.
INK_ACCOUNTS = frozenset({"rocksfalls", "americanfootballfights", "coverededit", "basketballmomentsus", "foodservicecrash"})
INK_TOPICS = ("general", "adjacent", "general", "on", "general",
              "adjacent", "general", "on", "adjacent", "general")


def ink_topics_for(account):
    if account == "americanfootballfights":
        return ("on", "adjacent", "on", "on", "general", "on", "on", "adjacent", "on", "on")
    return INK_TOPICS


def ink_plan(account, number):
    """One-based per-account editorial sequence. Each 10 has a channel mix and 3 cameos."""
    if account not in INK_ACCOUNTS or type(number) is not int or number < 1:
        raise ValueError("invalid pilot account or sequence")
    pos = (number - 1) % 10
    return {"topic": ink_topics_for(account)[pos], "mascot": pos in (0, 3, 7), "daily": 4, "night": 3}


def ink_check(row):
    """Only opt-in, reviewed rows. A topical exception is not approval."""
    if row.get("account") not in INK_ACCOUNTS:
        return "ink-v1: account outside pilot"
    if row.get("approved") is not True:
        return "ink-v1: editorial approval missing"
    if not str(row.get("cover") or "").strip() or not row.get("caption"):
        return "ink-v1: missing cover or caption"
    if row.get("topic") not in INK_TOPICS:
        return "ink-v1: missing editorial topic"
    try:
        plan = ink_plan(row["account"], row.get("ink_index"))
    except ValueError:
        return "ink-v1: missing ordinal"
    if row["topic"] != plan["topic"]:
        return "ink-v1: topic differs from rotation"
    prefix = {"rocksfalls": "RF", "americanfootballfights": "AF", "coverededit": "CE", "basketballmomentsus": "BM", "foodservicecrash": "FS"}[row["account"]]
    if plan["mascot"] or row.get("mascot"):
        if not re.fullmatch(prefix + r"(?:0[1-9]|[12][0-9]|3[0-6])", str(row.get("mascot"))):
            return "ink-v1: invalid mascot"
    if STEREO.search(row["cover"] + " " + row["caption"]):
        return "ink-v1: stereotype"
    return None


def classify(acc, cover, caption="", *, experiment=None, topic=None):
    """("on"|"adjacent"|"off"|"ban", причина)."""
    cover = cover or ""
    text = f"{cover}\n{(caption or '')[:600]}"
    if STEREO.search(cover) or STEREO.search((caption or "")[:300]):
        return "ban", "стереотип о поле/расе (ТЗ п. 6)"
    if experiment == "ink-v1" and acc in INK_ACCOUNTS:
        if STEREO.search(caption or ""):
            return "ban", "стереотип"
        if topic in INK_TOPICS:
            return topic, "ink-v1: editorial"
        return "off", "ink-v1: classify manually"
    if acc == "womandrivings" and SHE.search(cover):
        return "ban", "женщина за рулём на обложке — стереотип о поле (ТЗ п. 6)"
    if acc in NO_RELATIONS and (RELATIONS.search(cover) or PSYCH.search(cover)):
        return "ban", "отношения/психология на нишевой странице (ТЗ п. 3)"
    if acc in GENERAL:
        return "on", "общая страница"
    rx = ON.get(acc)
    if not rx:
        return "on", "нет словаря темы"
    if rx.search(cover):
        return "on", "тема на обложке"
    if acc in NO_RELATIONS and RELATIONS.search((caption or "")[:400]):
        return "ban", "отношения/пары в подписи на нишевой странице (ТЗ п. 3)"
    if rx.search(text):
        return "adjacent", "тема только в подписи"
    return "off", "не по теме страницы"


def share_ok(acc, recent_classes, new_class, *, experiment=None):
    """Нишевая страница: среди последних WINDOW постов (включая новый) не больше 1 не «on». Возвращает причину отказа или None."""
    if experiment == "ink-v1" and acc in INK_ACCOUNTS:
        if new_class not in INK_TOPICS:
            return "ink-v1: blocked or unclassified"
        bucket = list(recent_classes)[-9:] + [new_class]
        if len(bucket) == 10 and any(bucket.count(t) != ink_topics_for(acc).count(t) for t in set(INK_TOPICS)):
            return "ink-v1: incorrect topic mix for " + acc
        return None
    if acc in GENERAL or new_class == "on":
        return None
    if new_class in ("ban", "off"):
        return "не по теме страницы"
    last = list(recent_classes)[-(WINDOW - 1):] + [new_class]
    if sum(1 for c in last if c != "on") > 1:
        return f"смежных уже {sum(1 for c in last[:-1] if c != 'on')} из последних {len(last) - 1} — тема страницы ≥75% (ТЗ п. 3)"
    return None


if __name__ == "__main__":
    import sys
    print(classify(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else ""))

"""Working out what the driver asked, and the engineer's built-in answers.

Plain matching on this PC. It knows the usual questions, the words of racing, and
the ways a driver tells her to coach differently. It can't follow free conversation:
that's brain.py, and when it's on, everything but the quick calls goes there. So
this must never guess. A wrong answer is worse than "I can't work that one out".
"""
from __future__ import annotations

import difflib
import re

# words that mean the same thing here, including what the listening model
# writes when it mishears them over engine noise
SAME = {
    "tires": "tyres", "tire": "tyres", "tyre": "tyres", "rubber": "tyres",
    "petrol": "fuel", "fuels": "fuel",
    "pitch": "pit", "pick": "pit", "pits": "pit", "pitting": "pit", "box": "pit", "boxing": "pit",
    "litres": "add", "liters": "add",
    "proposition": "position", "positions": "position", "place": "position", "placed": "position",
    "quite": "quiet", "silent": "quiet", "silence": "quiet", "hush": "quiet",
    "corners": "corner", "turn": "corner", "turns": "corner",
    "abs's": "abs", "antilock": "abs",
    "break": "brake", "breaks": "brake", "brakes": "brake", "braking": "brake", "breaking": "brake",
    "rotate": "rotation", "rotating": "rotation", "understeer": "slide", "oversteer": "slide",
    "understeering": "slide", "oversteering": "slide", "sliding": "slide", "slides": "slide", "balance": "slide",
    "accelerate": "throttle", "accelerating": "throttle", "acceleration": "throttle", "power": "throttle",
    "wheelspin": "traction", "spinning": "traction", "tc": "traction",
}
KNOWN = ["fuel", "tyres", "pit", "position", "quiet", "talking", "corner", "losing", "remaining", "incidents",
         "repeat", "minutes", "session",
         "traction", "rotation", "throttle", "brake", "slide", "understand", "explain"]


def words(text: str) -> list[str]:
    out = []
    for w in re.findall(r"[a-z']+|\d+", text.lower().replace("’", "'")):
        w = SAME.get(w, w)
        if len(w) >= 5 and w not in KNOWN:
            near = difflib.get_close_matches(w, KNOWN, n=1, cutoff=0.82)
            w = near[0] if near else w
        out.append(w)
    return out


ORDER = "zeroth first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth".split()


def corner_number(w) -> int | None:
    """"corner five", "turn 5", "the fifth corner" -> 5"""
    for a, b in zip(w, w[1:]):
        if a == "corner" and (b.isdigit() or b in ONES[1:]):
            return int(b) if b.isdigit() else ONES.index(b)
        if b == "corner" and a in ORDER[1:]:
            return ORDER.index(a)
    return None


def which_corner(text: str, info: dict) -> int | None:
    """The corner they mean: by number, or "that one", "the next one"."""
    w = words(text)
    n, s = corner_number(w), " ".join(w)
    if n is not None:
        return n
    if re.search(r"\bnext corner\b|corner coming up", s):
        return info.get("next")
    if re.search(r"\b(that|this|last|previous) (corner|one|hairpin|chicane|bend)\b|back there|just then|through there|(in|at) there", s):
        return info.get("just")
    return None


# What they tell her, rather than ask. All of it only changes how she coaches.
MISTAKE = r"\b(my|own) (own )?(fault|mistake|bad|error)\b|\bi (just )?(messed|stuffed|screwed|cocked|locked|spun|binned|ruined)\b|" \
          r"(ignore|forget|scrap|don't (worry about|count)) (that|this|the last) (lap|one)|" \
          r"(stuck|held up) (behind|by|in)|\b(got|was) (held up|blocked|baulked)|\b(in|hit|had|got) traffic"


def told(text: str) -> tuple | None:
    """(what to do, detail) for the things a driver says to change the coaching."""
    s = " ".join(text.lower().replace("\u2019", "'").split())
    asks = s.endswith("?") or re.match(r"(why|how|what|when|where|which|who|am|is|are|do|does|did|can|could|should|would|will)\b", s)
    m = re.match(r"(?:(?:hey|ok|okay|please|can you|could you|i want you to|just)[, ]+)*(?:remember|make a note|note|keep in mind)(?: that)?[, ]+(.{6,})", s)
    if m:                                         # as it was said, capitals and all
        return "remember", cap(re.sub(r"[.?!]+$", "", " ".join(text.split())[-len(m[1]):]))
    w = words(s)
    corner = "corner" in w or re.search(r"\bthat one\b", s)
    if corner and re.search(r"\b(stop|don't|dont|no more|quit|skip|leave|forget|enough|drop)\b", s) \
            and re.search(r"\b(tell|telling|talk|talking|tips?|coach|coaching|remind|reminding|mention|mentioning|about|skip|leave|going on)\b", s) \
            and not re.match(r"(why|how|what)\b", s):
        return "skip", None
    if corner and not re.match(r"(why|how|what|should|did)\b", s) and re.search(r"\b(work(ing)? on|focus(ing)?( on)?|concentrate on|practi[sc]e)\b", s):
        return "focus", None
    if re.search(r"\b(all|every|any|other|whole) (the )?(other )?(corners?|turns?|lap|track)\b", s) and re.search(r"\b(back to|coach|work on|focus on|go back)\b", s) and not asks:
        return "all", None
    if re.search(r"(less detail|fewer words|shorter|keep it (short|brief|simple)|too (much (talking|detail|information|info)|long|wordy)|talk less|one thing at a time)", s):
        return "detail", "brief"
    if re.search(r"(more detail|explain (it |things )?(more|better|properly)|longer answers|tell me more|too (short|brief|vague)|talk more)", s) and len(w) <= 10:
        return "detail", "full"
    if not asks and re.search(r"(didn't|did not|doesn't|not|isn't|wasn't) (really )?(work|working|help|helping|helped)\b|(made|makes|making) (it|me|that) (worse|slower)|(feels?|felt|was|it's|that's) (a lot |much |even |way )?(worse|slower)", s):
        return "worse", None
    if re.search(MISTAKE, s) and not re.match(r"(why|how|what|was|did)\b", s):
        return "mistake", None
    if not asks and re.search(r"(that|it) (really )?(worked|helped|works)\b|(feels?|felt|was|it's|that's) (a lot |much |heaps |way )?(better|quicker|faster)", s):
        return "better", None
    return None


# What she says when asked what a word means. Longer names first, so "trail braking" beats "braking".
MEANS = {
    r"trail ?brak(e|ing)": "Trail braking is easing off the brake slowly as you turn in, instead of letting it all go first. The weight stays on the front tyres, so the car turns better.",
    r"threshold brak(e|ing)": "Threshold braking is pressing the brake as hard as you can just before the wheels lock or the ABS cuts in.",
    r"brake bias": "Brake bias is how the braking is shared between the front and the rear. More to the front is steadier. More to the rear helps it turn, but the rear can step out.",
    r"rotation|rotate": "Rotation is how much the car has turned towards the exit. You want most of it done before you go to the throttle, otherwise the car runs wide.",
    r"under ?steer": "Understeer is the front sliding. You turn the wheel more and the car doesn't turn any tighter. Take a little steering off, or wait on the throttle.",
    r"over ?steer": "Oversteer is the rear sliding, so the car turns more than you asked. Be smoother off the brake going in, or gentler with the throttle coming out.",
    r"late apex": "A late apex means touching the inside a bit further round the corner. You turn in later, and the car's straighter when you want full throttle.",
    r"double apex": "A double apex is one long corner where you touch the inside twice. Be patient in the middle and get the second one right.",
    r"apex": "The apex is the point where you're closest to the inside of the corner.",
    r"min(imum)? speed|apex speed": "Minimum speed is the slowest you go in the corner. Too low and you've braked too much. Too high and the car runs wide.",
    r"lift (and|n) coast": "Lift and coast is coming off the throttle before you brake and rolling for a moment. It saves fuel, and the brakes.",
    r"short ?shift(ing)?": "Short shifting is changing up early. There's less pull at the rear wheels, so it helps when they're spinning up.",
    r"weight transfer": "Weight transfer is the load moving around the car. Brake and it goes to the front tyres, accelerate and it goes to the rear. The loaded end grips more.",
    r"slip angle": "Slip angle is the small difference between where the tyre points and where it's really going. A little gives the most grip. Too much is a slide.",
    r"(traction|friction|grip) circle": "It means a tyre only has so much grip to share between braking, turning and accelerating. Ask for more turning, and you have to brake less.",
    r"traction control|\btc\b": "Traction control cuts the engine's power when the rear tyres spin up. It saves you, but it costs time, so squeeze the throttle and try not to need it.",
    r"\babs\b": "A B S lets the brake off for a moment when a wheel's about to lock. It keeps you steering, but if you lean on it the car stops and turns worse.",
    r"lock(ing|ed)?[ -]?ups?|locking": "Locking up is when you brake so hard a wheel stops turning. It slides, it won't steer, and it takes longer to stop.",
    r"marbles": "Marbles are bits of worn tyre off the racing line. They're slippery, so stay on the clean part of the road.",
    r"dirty air": "Dirty air is the messy air behind another car. You get less downforce in it, so the front washes wide in quick corners.",
    r"slip ?stream|\btow\b|drafting|draft": "It's the easier air behind another car on a straight. You go faster for the same power, so your braking point comes up sooner.",
    r"under ?cut": "An undercut is stopping before the car you're racing, then using fresh tyres to gain time while they're still out on old ones.",
    r"over ?cut": "An overcut is staying out longer than the car you're racing, and using the clear track to gain time before you stop.",
    r"delta": "Delta is the time difference between two laps, or two cars. Minus means you're quicker.",
    r"turn[- ]?in": "Turn in is the moment you start steering into the corner.",
    r"track[- ]?out": "Track out is where you let the car run to the outside edge on the exit, so you can use all the road.",
    r"racing line": "The racing line is the path that gets you through quickest: outside to inside, then back to the outside, using all the road.",
    r"chicane": "A chicane is two or more tight corners one after the other, in opposite directions. Give up a little in the first to get a good run out of the last.",
    r"hairpin": "A hairpin is a very tight, slow corner that turns you right back. Get the car turned, then get a good exit.",
    r"kerbs?|curbs?": "The kerb is the raised edge of the track. Flat ones are free road. Tall ones can unsettle the car.",
    r"stint": "A stint is the run of laps between two stops.",
}


def means(text: str) -> str | None:
    """"What's trail braking?" """
    s = " ".join(text.lower().replace("\u2019", "'").split())
    m = re.search(r"(?:what(?:'s| is| are| does| do you mean by| do you mean when you say)|explain|define|meaning of)(?: (?:a|an|the|by|when you say))* (.+)", s)
    if not m or re.search(r"\b(my|i|i'm|we|our|corner|turn \w+|am)\b", m[1]):
        return None
    for term, answer_ in MEANS.items():
        if re.match(rf"(?:{term})(?: (?:mean|exactly|actually|again))*[ ?.!]*$", m[1]):
            return answer_
    return None


def understand(text: str) -> str | None:
    """The kind of question, "" if nothing was heard, None if it wasn't understood."""
    w = words(text)
    if not w:
        return ""
    if means(text):
        return "means"
    if told(text):
        return "told"
    low = text.lower()
    if re.search(r"\b(on|off|to|the) (the )?gas\b", low) and not re.search(r"how much|laps|left|litre", low):
        w = ["throttle" if x == "gas" else x for x in w]
    w = ["fuel" if x == "gas" or x == "feel" and len(w) <= 3 and w[0] in ("my", "how", "how's") else
         "slide" if x == "grip" and re.search(r"front|rear|back|exit|entry|corner", low) else
         "tyres" if x == "grip" else
         "pit" if x == "stop" and re.search(r"\b(fuel|when|next|last|my|our|a|the|to) stop\b|^(do|should) (i|we) stop", low) else x for x in w]
    s, has = " ".join(w), set(w).intersection
    neg = has({"no", "don't", "dont", "stop", "not", "less"}) or "pit talk" in s or "leave me" in s
    chat = has({"talk", "talking", "talk's", "speak", "speaking", "chat", "chatting", "tips", "coaching", "advice", "messages"})
    others = r"(they|others|other (cars|drivers|guys|people)|everyone|leader|leaders|fastest car|quickest car|guy in front|car (in front|ahead)|(he|she)('s| is))"
    # quiet and talk again come first: getting these wrong is the most annoying
    if "leave me" in s or "shut up" in s or has({"quiet"}) or "radio off" in s or \
            (chat and (neg or re.search(r"\bstop (talk|speak|chat|tips|coach|talking|speaking|chatting|coaching)", s)) and len(w) <= 9
             and not re.search(r"\b(about|on|why|how|what|understand)\b", s)):
        return "talk" if re.search(r"(no need|don't|stop|not) .*quiet", s) else "quiet"
    if len(w) <= 10 and not re.search(r"\b(about|corner|how|why|what)\b", s) and re.search(
            r"\b(talk|talking|speak|speaking|chat|chatting)\b.*\b(me|again|back)\b|\b(start|resume|keep|carry on) (talking|coaching|speaking)|"
            r"\b(tips|coaching|messages) (back )?(on|again)\b", s):
        return "talk"
    if re.search(r"(say|repeat|come) (that|again)|repeat|didn't (hear|catch)|say again|pardon|what did you say", s):
        return "repeat"
    if re.search(others, s) and has({"faster", "fastest", "quicker", "quickest", "gaining", "doing", "beat", "catch", "time", "compare", "different"}):
        return "rival"
    if has({"abs", "locking", "lock"}) or "a b s" in s or "b s" in s:
        return "abs"
    if has({"traction"}) or re.search(r"\bt c\b|wheel ?spin", s):
        return "tc"
    if has({"slide"}) or re.search(r"(under|over) ?steer|(rear|back|front) (is |end )?(loose|stepping|going|washing|pushing)", s):
        return "slide"
    if has({"rotation"}) or re.search(r"(car|it) (to|won't|doesn't) corner|won't corner|nose in", s):
        return "rotation"
    if has({"throttle"}):
        return "throttle"
    if has({"brake", "trail"}):
        return "brake"
    if len(w) <= 9 and re.search(r"\bwhy\b", s) or re.search(r"what (do|does|did) (you|that) mean|explain|(don't|dont|not|didn't) (really )?(understand|get (it|that|you))", s):
        return "why"
    if s in ("how", "but how", "and how", "ok how", "okay how") or re.search(
            r"how (do|can|should|would|could) (i|you|we) (do|fix|stop|avoid|get|carry|change|improve|go|make)( |$)(?!.*(fuel|tyres|pit))|tell me how", s):
        return "how"
    if re.search(r"what else|anything else|next one|another one|and after that|what('s| is) next", s):
        return "else"
    if has({"corner"}) and corner_number(w) is not None:
        return "corner"
    if has({"fuel"}):
        return "add" if has({"add", "need", "put", "take", "stop", "pit"}) else "fuel"
    if has({"add"}):
        return "add"
    if has({"tyres"}):
        return "tyres"
    if has({"incidents", "incident"}) or re.search(r"\bx's\b|\bmany x\b", s):
        return "incidents"
    if has({"pit"}):
        return "pit"
    if has({"losing", "lose", "slow", "slowest", "improve", "quicker", "faster"}) or re.search(
            r"(which|what|worst|how (was|is|about)|that|last) corner|find (some |more |the )?(time|pace)|what (should|do|can) i (work|need to work|do)\b|what to (work on|fix|improve)", s):
        return "corners"
    if has({"position"}) or re.search(r"where am i|who's (leading|winning)|am i winning", s):
        return "position"
    if has({"remaining", "minutes", "left", "long", "many", "end", "finish"}) and \
            has({"laps", "time", "race", "minutes", "session", "long", "remaining"}):
        return "left"
    if has({"pace", "laptime"}) or re.search(r"(my|the|that) last lap\b|^last lap|\b(my|that|how('s| is| was)|what('s| is| was)) (my |the |that )?(last |best )?(lap|time)\b|lap times?", s):
        return "lap"
    if re.search(r"(can|do) you (hear|copy|read)|radio check|are you there|^(hello|hi|hey|copy|check|you there)\b", s) and len(w) <= 6:
        return "check"
    if len(w) <= 6 and has({"thanks", "thank", "cheers", "nice", "okay", "ok", "good", "great", "copy", "yep", "yeah", "understood"}) and "?" not in text:
        return "thanks"
    return None


# The only questions kept from Claude when open conversation is on: short, plain ones
# about a number on the car, where the built-in answer is instant and exact.
QUICK = {"fuel": r"fuel|petrol", "add": r"fuel|petrol|lit(re|er)s?", "pit": r"pit|pits|box|stop", "tyres": r"tyres?|tires?",
         "position": r"position|place|where am i", "left": r"left|to go|remaining|long", "lap": r"last lap|lap time|pace",
         "incidents": r"incidents?|x's", "check": r"hear|radio check|copy|there", "thanks": r"thanks?|cheers"}


def is_open(text: str, kind: str) -> bool:
    """With open conversation on: does this go to Claude?"""
    low = text.lower()
    return not (kind in QUICK and re.search(rf"\b({QUICK[kind]})\b", low) and len(re.findall(r"[\w']+", text)) <= (4 if kind == "thanks" else 9)
                and not re.search(r"\b(if|should|would|could|instead|why|because|but|feel|feels|think|reckon|corner|turn|brake|and)\b", low))


ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen " \
       "sixteen seventeen eighteen nineteen".split()
TENS = "- - twenty thirty forty fifty sixty seventy eighty ninety".split()


def num(n) -> str:
    n = int(n)
    if n >= 100 and n < 1000:
        return f"{'a' if n < 200 else ONES[n // 100]} hundred" + (f" and {num(n % 100)}" if n % 100 else "")
    if n < 0 or n > 999:
        return str(n)
    return ONES[n] if n < 20 else TENS[n // 10] + ("" if n % 10 == 0 else f" {ONES[n % 10]}")


def many(n, one: str) -> str:
    return f"{num(n)} {one}" + ("" if int(n) == 1 else "s")


def spoken(s: str) -> str:
    """The same words the screen shows, written the way they're said."""
    s = re.sub(r"(\d+)\.(\d)", lambda m: f"{num(m[1])} point {num(m[2])}", s)
    for unit, one in ((r" m\b", "metre"), (r" km/h", "kilometre"), (r"%", "percent")):
        s = re.sub(r"(\d+)" + unit, lambda m: f"{num(m[1])} percent" if one == "percent" else
                   many(m[1], one) + (" an hour" if one == "kilometre" else ""), s)
    s = re.sub(r"\d+", lambda m: num(m[0]), s)
    return s.replace("ABS", "A B S")


def lap_words(t: float) -> str:
    """88.31 -> "one twenty eight point three" """
    tenths = round(t * 10)
    m, rest = divmod(tenths, 600)
    sec, dec = divmod(rest, 10)
    lead = f"{num(m)} " + (f"oh {num(sec)}" if sec < 10 else num(sec)) if m else num(sec)
    return f"{lead} point {num(dec)}"


def cap(s: str) -> str:
    return s[:1].upper() + s[1:]


# The voice is clearest in one flowing sentence. Very short ones get rushed, and a
# number in one can be lost, so anything that matters goes in a longer line.
def refuel(stop: dict) -> str:
    return "we'll fill the tank" if stop["fill"] else f"we'll put in {many(stop['add'], 'litre')} of fuel"


QUIET = "Copy that, I'll leave you to it. I'll only call you when it's time to box, so just shout if you need me."
TALK = "Okay, I'm back with you."
HELLO = "Okay, radio check. I'm here whenever you need me."
NOTHING = "Sorry, I didn't hear anything there. Say that again?"
ALONE = "I heard you, but I can't work that one out on my own. Switch on open conversation on the Host page, and you can ask me anything."
PARTLY = "I can't reach Claude, so here's what your laps say."
LOST = "Sorry, I couldn't get an answer to that one. Ask me again in a moment."
NOT_READY = "I heard you, but I can't reach Claude right now, so I can only help with your corners, fuel and tyres for the moment."

WAIT = "Yeah, give me a second, I'm just having a look at that for you."


TECHNIQUE = ("rival", "corners", "corner", "how", "why", "else", "slide", "abs", "tc", "rotation", "brake", "throttle")
# which causes (see technique.explain) each question is about
ABOUT = {"rotation": ("fast_hands", "push", "turn_twice", "more_steer", "shift_late", "catch_entry", "catch_power", "abs_turn", "release_early", "lock", "release_late", "coast",
                      "power_early", "turned_late", "turn_early", "fast_in"),
         "brake": ("brake_twice", "brake_early", "brake_late", "soft_brake", "release_late", "release_early", "abs", "abs_turn", "fast_in", "vary"),
         "throttle": ("power_early", "more_steer", "catch_power", "lift", "lower_gear", "spin", "late_throttle", "slow_ramp", "unwind")}


KEYS = {**ABOUT, "abs": ("abs", "abs_turn"), "tc": ("spin", "lift", "lower_gear"), "slide": ("push", "catch_entry", "catch_power", "fast_hands", "turn_twice")}


def technique_answer(kind: str, info: dict, learning: str) -> str:
    """Questions about driving. Everything said comes from the last few laps. Sets
    info["topic"] to the corner it talked about, so "how?" can follow."""
    corners = info.get("corners") or []
    work = sorted((c for c in corners if c.get("cue")), key=lambda c: c["rank"])
    enough = info.get("laps", 0) >= 3 and any(c.get("hist") for c in corners)
    spot, what = info.get("topic") or (None, None)
    now = next((c for c in work if c["n"] == spot), None)

    def name(c):
        return f"corner {c['n'][1:]}"

    def lost(c):
        return f"about {many(max(1, round(c['cue']['loss'] * 10)), 'tenth')}"

    def best(c, keys=None):
        """The cause they're asking about in this corner, or the main one."""
        for x in [c["cue"], *c["cue"].get("also", [])]:
            if keys is None or x["key"] in keys or set(x.get("covers", ())) & set(keys):
                return x
        return None

    def about(c, keys):
        """Remember the corner and cause, if it's one of these, for a follow-up."""
        for x in [c["cue"], *c["cue"].get("also", [])] if c.get("cue") else []:
            if x["key"] in keys:
                info["topic"] = (c["n"], x["key"])
                return

    def tell(c, cause=None):
        cause = cause or c["cue"]
        info["topic"] = (c["n"], cause["key"])
        return f"In {name(c)} on my map you're losing {lost(c)}. {cause['why']} So {cause['say']}."

    # They named a corner, or said "that one": answer about that corner, never another
    asked = which_corner(info.get("said") or "", info)
    if asked is not None and kind not in ("rival", "else"):
        c = next((c for c in corners if c["n"] == f"T{asked}"), None)
        if not c:
            return f"I only count {many(len(corners), 'corner')} on my map." if corners else learning
        if not c.get("hist") or not enough:
            return learning
        did, keys = c.get("did") or {}, KEYS.get(kind)
        if kind == "abs" and did.get("abs_s") is not None and did["abs_s"] < 0.15:
            return f"No, you're hardly touching the ABS in {name(c)}."
        if not c.get("cue"):
            usual = sorted(c["hist"])[len(c["hist"]) // 2]
            if usual >= 0.05:
                return f"You're usually about {many(max(1, round(usual * 10)), 'tenth')} slower in {name(c)}, but I can't see one clear reason for it yet."
            return f"{cap(name(c))} looks fine. You're matching {info.get('ref_who') or 'your best'} there."
        cause = best(c, keys)
        if cause and kind in ("how", "why"):
            info["topic"] = (c["n"], cause["key"])
            return f"In {name(c)}: {cause[kind]}"
        if cause:
            return tell(c, cause)
        return f"I don't think that's it. {tell(c)}"
    if kind in ("how", "why"):
        c = now or (work[0] if work else None)
        if not c:
            return "There's nothing I'd change yet." if enough else learning
        cause = next((x for x in [c["cue"], *c["cue"].get("also", [])] if x["key"] == what), c["cue"])
        info["topic"] = (c["n"], cause["key"])
        return cause[kind] if now else f"In {name(c)}: {cause[kind]}"
    if kind == "rival":
        r = info.get("rival")
        if not r:
            return "I need a few laps from you and from a quicker car in your class first."
        if r["gap"] <= 0.05:
            return "Nobody in your class is lapping quicker than you right now."
        from .rivals import MIN_GAIN, describe
        top = sorted((c for c in r["corners"] if c["gain"] >= MIN_GAIN), key=lambda c: -c["gain"])[:2]
        s = f"The quickest car in your class{'' if r['same_car'] else ', which is a different car to yours,'} is about " \
            f"{r['gap']:.1f} seconds a lap faster."
        if not top:
            return s + " It's a little bit everywhere, no one corner."
        for c, lead in zip(top, ("Most of it is in", "Then there's")):
            bits = describe(c)
            s += f" {lead} {name(c)}, about {many(max(1, round(c['gain'] * 10)), 'tenth')}." + (f" It {' and '.join(bits[:2])}." if bits else "")
        info["topic"] = (top[0]["n"], "rival")
        return s
    if not enough:
        return learning
    if kind == "corners":
        return tell(work[0]) if work else "Nothing really stands out. Keep doing what you're doing."
    if kind == "else":
        rest = [c for c in work if c["rank"] > (now["rank"] if now else 1)]
        return tell(rest[0]) if rest else "That's the lot. Nothing else stands out."

    if kind == "abs":
        seen = [c for c in corners if (c.get("did") or {}).get("abs_s") is not None]
        if not seen:
            return "I'm not getting any ABS information from this car."
        total = sum(c["did"]["abs_s"] for c in seen)
        c = max(seen, key=lambda c: (c["did"]["abs_turn_s"] or 0) * 2 + c["did"]["abs_s"])
        d = c["did"]
        if total < 0.4 or d["abs_s"] < 0.15 or (total < 1.0 and d["abs_s"] < 0.3):
            return "No, you're hardly touching the ABS. Your braking pressure's fine."
        about(c, ("abs", "abs_turn"))
        s = f"You're in the ABS for about {total:.1f} seconds a lap, and {name(c)} is the worst."
        s += f" You lose {lost(c)} there." if c.get("cue") else " You're not losing time there against your best, but your best lap may have the same habit."
        if (d["abs_turn_s"] or 0) >= 0.15:
            return s + " You're still in it while you're turning, so let the brake off as the steering goes on."
        at = d.get("abs_at")
        return s + (f" It cuts in at about {round(at * 20) * 5}% brake, so squeeze to just under that, and ease off as the car slows."
                    if at and at >= 0.4 else " Squeeze a little less, and ease off as the car slows.")
    if kind == "tc":
        unsure = "iRacing doesn't tell me when traction control cuts in, but I can see the tyres spinning up."
        seen = [c for c in corners if (c.get("did") or {}).get("spin") is not None]
        if not seen:
            return "iRacing doesn't tell me when traction control cuts in, and I can't work it out yet."
        c = max(seen, key=lambda c: c["did"]["spin_s"] or 0)
        if (c["did"]["spin_s"] or 0) < 0.25:
            return "I don't think so. iRacing doesn't show traction control directly, but your tyres aren't spinning up on the way out."
        about(c, ("spin", "lift"))
        return f"{unsure} It's worst out of {name(c)}, up to {round(c['did']['spin'] * 100)}% faster than the road. " \
               "Squeeze to half throttle, open the steering, then feed in the rest. Fix that before you change the setting" \
               + (f", you're on {round(info['tc'])} now." if isinstance(info.get("tc"), (int, float)) else ".")
    if kind == "slide":
        worst = {k: max((c for c in corners if (c.get("did") or {}).get(k) is not None), key=lambda c: c["did"][k], default=None)
                 for k in ("push", "catch")}
        if not any(worst.values()):
            return learning
        bits = []
        if worst["push"] and worst["push"]["did"]["push"] >= 0.15:
            c = worst["push"]
            about(c, ("push",))
            bits.append(f"The front slides most in {name(c)}. You add {round(c['did']['push'] * 100)}% more steering and it doesn't "
                        "turn any tighter, so take a little lock off and wait for it to bite.")
        if worst["catch"] and worst["catch"]["did"]["catch"] >= 0.15:
            c = worst["catch"]
            about(c, ("catch_entry", "catch_power"))
            bits.append(f"The rear slides most in {name(c)}, where you're catching it with opposite steering.")
        return " ".join(bits) or "No, the car's balanced. Your steering matches how much it's turning."
    # rotation, brake, throttle: the costliest corner where that's part of the problem
    for c in work:
        for cause in [c["cue"], *c["cue"].get("also", [])]:
            if cause["key"] in ABOUT[kind] or set(cause.get("covers", ())) & set(ABOUT[kind]):
                return tell(c, cause)         # asked about the throttle, but it starts with the brake: say so
    thing = {"rotation": "rotation", "brake": "your braking", "throttle": "your throttle"}[kind]
    tip = " If you want more, keep about 10% brake on as you start to turn, and let it fade away by the apex." if kind == "rotation" else ""
    return f"I can't see {thing} costing you time, compared with {info.get('ref_who') or 'your best'}.{tip}"


def answer(kind: str, info: dict, last_lap: float | None = None, incidents: int | None = None) -> str:
    """One short reply. `info` is what the 4th screen's race page shows, so the
    two never disagree."""
    fuel, plan, ty, ses = info.get("fuel") or {}, info.get("plan"), info.get("tyres") or {}, info.get("session") or {}
    learning = "Give me a couple more laps and I'll have that for you."
    stop = plan if plan and plan["kind"] == "stop" else None
    if kind == "fuel":
        if fuel.get("laps_left") is None:
            return f"You've got {many(round(fuel['litres']), 'litre')} in the tank. {learning}" if fuel.get("litres") is not None \
                else "I can't see your fuel just yet."
        s = f"You've got about {many(int(fuel['laps_left']), 'lap')} left in the tank"
        if stop:
            return f"{s}, so box this lap." if stop["now"] else f"{s}, so we'll box by lap {num(stop['latest'])}."
        return s + ({"none": ", and that gets us to the end.", "tight": ". It's a bit tight to the end, so save a little."}
                    .get(plan["kind"], ".") if plan else ".")
    if kind in ("pit", "add"):
        if not plan:
            return learning if info.get("race") else "We're not in a race, so there's no stop to plan."
        if plan["kind"] == "none":
            return "We don't need to stop, you've got the fuel to finish."
        if plan["kind"] == "tight":
            return "No stop, but fuel's a bit tight, so save a little where you can."
        amount = refuel(stop)
        if stop["now"]:
            return f"Box this lap, box this lap, and {amount}."
        if kind == "add":
            return cap(f"{amount}, and that gives us a lap in hand.") if not stop["fill"] \
                else cap(f"{amount}, and I make it {many(stop['stops'], 'more stop')}.")
        latest = f"lap {num(stop['latest'])}"
        if stop["stops"] > 1:
            return f"We'll box by {latest}, and {amount}."
        when = f"any time from lap {num(stop['open'])}" if stop["open"] > stop["lap"] else "any time now"
        return f"You can box {when}, {latest} at the latest, and {amount}."
    if kind == "tyres":
        n = ty.get("laps") or 0
        if ty.get("loss") is None:
            return f"They've done {many(n, 'lap')}, so it's a bit early to say from your pace."
        if ty["status"] == "good":
            return f"Tyres are looking good, with {many(n, 'lap')} on them."
        lost = f"about {many(max(1, round(ty['loss'] * 10)), 'tenth')} a lap"
        return f"They're just starting to go off a little, {lost} so far." if ty["status"] == "fading" \
            else f"I think they're going off now. You're losing {lost}."
    if kind == "position":
        return f"You're in position {num(ses['position'])} at the moment." if ses.get("position") else "I haven't got a position for you yet."
    if kind == "left":
        t, togo = ses.get("time_left"), plan and plan.get("togo")
        bits = []
        if t:
            bits.append(cap(many(round(t / 60), "minute")) if t >= 90 else "Under two minutes")
        if togo:
            bits.append(f"about {many(togo, 'lap')}" if bits else f"About {many(togo, 'lap')}")
        return (", ".join(bits) + " to go.") if bits else "There's no finish to count down to in this one."
    if kind == "lap":
        if not last_lap or last_lap <= 0:
            return "I haven't got a lap time for you yet."
        best = info.get("ref_s")
        s = f"Last lap was a {lap_words(last_lap)}"
        gap = last_lap - best if best else None
        if gap is None:
            return s + "."
        if gap <= 0.05:
            return f"{s}, and that's right on your best pace."
        tenths = round(gap * 10)
        return f"{s}, so {many(tenths, 'tenth') if tenths < 20 else many(round(gap), 'second')} off {info['ref_who']}."
    if kind in TECHNIQUE:
        return spoken(technique_answer(kind, info, learning))
    if kind == "incidents":
        return "I can't see your incidents." if incidents is None else f"You're on {many(incidents, 'incident point')}."
    if kind == "check":
        return "Yeah, loud and clear."
    if kind == "thanks":
        return "No problem."
    if kind == "means":
        return spoken(means(info.get("said") or "") or ALONE)
    return ALONE

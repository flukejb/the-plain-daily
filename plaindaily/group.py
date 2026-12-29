"""Put articles about the same event together, using shared uncommon words."""
import math
import re
from collections import Counter, defaultdict

STOP = set("""a an and are as at be been but by for from had has have he her his how in into is it its more new not of
on or our over said says say she so than that the their them they this to up was we were what when where which who why
will with after about amid before could would should can may might us u.s year years day days week monday tuesday
wednesday thursday friday saturday sunday also just one two three first last time people news report reports told
according here you your out off all some no if there these those being while during between against""".split())


def words(text):
    out = []
    for w in re.findall(r"[a-z0-9][a-z0-9'’.-]*", text.lower()):
        w = re.sub(r"['’]s$", "", w.strip(".'’-"))
        if len(w) > 4:
            w = re.sub(r"(ing|ed|es|s)$", "", w)
        if len(w) > 1 and w not in STOP:
            out.append(w)
    return out


def group(articles, threshold):
    """Greedy average-link grouping on TF-IDF cosine similarity. Returns lists of articles."""
    bags = []
    for a in articles:
        bag = Counter(words(a["text"][:350]))
        for w in words(a["title"]):
            bag[w] += 2
        bags.append(bag)
    df = Counter(w for b in bags for w in b)
    n = len(articles)
    vecs = []
    for b in bags:
        v = {w: (1 + math.log(c)) * math.log((n + 1) / df[w]) for w, c in b.items()}
        size = math.sqrt(sum(x * x for x in v.values())) or 1
        vecs.append({w: x / size for w, x in v.items()})
    where = defaultdict(list)
    sims = {}
    for i, v in enumerate(vecs):
        hit = Counter()
        for w, x in v.items():
            for j, y in where[w]:
                hit[j] += x * y
            where[w].append((i, x))
        for j, s in hit.items():
            if s >= threshold / 2:
                sims[j, i] = s
    owner = list(range(n))
    members = {i: [i] for i in range(n)}
    for (i, j), s in sorted(sims.items(), key=lambda kv: -kv[1]):
        a, b = owner[i], owner[j]
        if s < threshold:
            break
        if a == b:
            continue
        pairs = [sims.get((min(x, y), max(x, y)), 0) for x in members[a] for y in members[b]]
        if sum(pairs) / len(pairs) >= threshold * 0.8:
            for x in members[b]:
                owner[x] = a
            members[a] += members.pop(b)
    return [[articles[i] for i in m] for m in members.values()]

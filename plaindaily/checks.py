"""Mechanical checks on what the summarizer wrote. A statement that fails is not shown."""
import re

NUMBER_WORDS = {w: str(i) for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve".split())}
NUMBER_WORDS.update(first="1", second="2", third="3", dozen="12")
QUOTE = re.compile(r'"([^"]+)"')


def norm(text):
    text = text.replace("“", '"').replace("”", '"').replace("’", "'").replace("‘", "'")
    return re.sub(r"\s+", " ", text).strip()


def numbers(text):
    return {n.replace(",", "").rstrip(".") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text)}


def problems(text, source_text, loaded):
    """List what is wrong with one statement, given the text it is meant to come from."""
    text, source = norm(text), norm(source_text)
    found = []
    for q in QUOTE.findall(text):
        if q.strip(" .,;").lower() not in source.lower():
            found.append(f'quote not in the source: "{q}"')
    allowed = numbers(source) | {NUMBER_WORDS[w] for w in re.findall(r"[a-z]+", source.lower()) if w in NUMBER_WORDS}
    for n in sorted(numbers(text) - allowed):
        found.append(f"number not in the source: {n}")
    outside = QUOTE.sub(" ", text).lower()
    for w in loaded:
        if re.search(rf"(?<![\w-]){re.escape(w)}(?![\w-])", outside):
            found.append(f"loaded word: {w}")
    return found

"""Find open faults that may be the same as a new report.

This only finds candidates by machine name and location. The person decides.
"""
import re

NUMBERS = {
    "اول": "1", "اولي": "1", "ثاني": "2", "ثانيه": "2", "ثالث": "3", "ثالثه": "3",
    "رابع": "4", "رابعه": "4", "خامس": "5", "خامسه": "5",
    "واحد": "1", "اثنين": "2", "ثنين": "2", "ثلاثه": "3", "اربعه": "4", "خمسه": "5",
    "سته": "6", "سبعه": "7", "ثمانيه": "8", "تسعه": "9", "عشره": "10",
    "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
    "first": "1", "second": "2", "third": "3", "fourth": "4", "fifth": "5",
}
IGNORED = {"رقم", "في", "number", "no", "the", "a", "in", "at"}


def words(text):
    """The words that matter, so "المكينة الثالثة" and "مكينه رقم ٣" come out equal."""
    text = text.lower().translate(str.maketrans("أإآةى٠١٢٣٤٥٦٧٨٩", "اااهي0123456789"))
    result = set()
    for word in re.findall(r"[^\W\d_]+|\d+", text):
        word = re.sub(r"^ال(?=\w{3})", "", word)
        word = re.sub(r"^ماكينه$", "مكينه", word)
        if word not in IGNORED:
            result.add(NUMBERS.get(word, word))
    return result


def numbers(found):
    return {word for word in found if word.isdigit()}


def looks_same(new, old):
    a, b = words(new["machine"]), words(old["machine"])
    if not a or not b or not (a <= b or b <= a):
        return False
    # The same machine name in line 1 and line 2 is two machines
    here, there = numbers(words(new["location"])), numbers(words(old["location"]))
    return not (here and there and here != there)


def find_similar(new, open_faults):
    return [fault for fault in open_faults if looks_same(new, fault)]

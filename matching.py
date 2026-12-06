"""Scores how likely a lost post and a found post describe the same item (0-100)."""
import re

STOP = {"the", "a", "an", "and", "of", "in", "on", "at", "my", "with", "is", "it", "near", "lost", "found"}


def words(text):
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP and len(w) > 1}


def score(lost, found):
    if lost["category"] != found["category"]:
        return 0
    gap = (found["happened_on"] - lost["happened_on"]).days
    if gap < -1:  # found well before it was lost
        return 0
    points = 30
    if lost["colour"] == found["colour"]:
        points += 20
    if lost["location"] == found["location"]:
        points += 20
    points += 15 if gap <= 2 else 8 if gap <= 7 else 0
    a = words(lost["title"] + " " + lost["description"])
    b = words(found["title"] + " " + found["description"])
    if a and b:
        points += round(15 * len(a & b) / min(len(a), len(b)))
    return points

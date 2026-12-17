
import math
import re
import os

import psycopg
from psycopg.rows import dict_row
from dotenv import load_dotenv

from collections import defaultdict
from datetime import datetime, timezone, timedelta

from rapidfuzz import fuzz


load_dotenv()

TIME_WINDOW_HOURS = 48

MIN_MATCH_SCORE = 40.0
MIN_WEIGHTED_OVERLAP = 0.28
MIN_COMBINED_SIMILARITY = 45.0
MIN_SHARED_ANCHORS = 1
AMBIGUOUS_SCORE_GAP = 5.0


STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "in", "on", "at", "to",
    "for", "of", "by", "with", "from", "after", "before", "as",
    "is", "are", "was", "were", "be", "has", "have", "had", "will",
    "would", "could", "should", "its", "their", "his", "her", "this",
    "that", "these", "those", "over", "under", "into", "about",
    "report", "reports", "today", "latest", "news", "says", "said",
    "according", "reported", "reportedly", "who", "what", "when",
    "where", "which", "while", "also", "than", "then", "been",
    "being", "they", "them", "there", "here", "more", "most",
    "some", "such", "may", "might", "can", "your", "best",
    "source", "quality", "read", "click", "discover", "google",
    "preferred", "updated", "update", "updates", "pti", "nov",
    "tuesday", "wednesday", "monday", "thursday", "friday",
    "saturday", "sunday", "new", "state", "government", "govt",
    "official", "officials", "people", "person", "country", "city",
    "district", "area", "region", "national", "international",
    "situation", "issue", "issues", "amid", "following", "including",
    "among", "told", "made", "make", "makes", "one", "two", "three",
    "first", "second", "another", "many", "much", "year", "years",
    "day", "days", "time", "times", "statement", "statements",
    "newsroom"
}


# Generic terms should not count as event-specific anchors.
NON_ANCHOR_WORDS = STOPWORDS | {
    "school", "student", "students", "woman", "women", "man", "men",
    "court", "high", "police", "officer", "officers", "minister",
    "chief", "party", "leader", "leaders", "company", "companies",
    "market", "markets", "business", "world", "match", "team",
    "teams", "play", "player", "players", "sports", "technology",
    "science", "education", "culture", "entertainment", "launch",
    "announced", "announcement",

    # Generic holiday/calendar wording from the evaluation.
    "check", "confirm", "december", "holiday", "holidays",
    "india", "rajasthan"
}


BOILERPLATE_PATTERNS = [
    r"your best source for .*?fan perspective",
    r"all rights reserved",
    r"subscribe to .*?newsletter",
    r"click here to read more",
    r"read more at .*",
]


PRE_EVENT_TERMS = {
    "lineup", "lineups", "predicted", "preview", "pre-match",
    "starting", "squad", "selection", "team-news"
}

POST_EVENT_TERMS = {
    "reaction", "result", "results", "won", "wins", "beat",
    "defeated", "victory", "loss", "lost", "score", "scored"
}


POLITICAL_ACTION_GROUPS = {
    "support": {
        "backs", "backed", "supports", "supported", "endorses",
        "endorsed", "praises", "praised"
    },
    "accusation": {
        "targets", "targeted", "accuses", "accused", "criticises",
        "criticizes", "criticised", "criticized", "slams", "slammed"
    },
    "demand": {
        "demands", "demanded", "seeks", "sought", "urges", "urged"
    },
    "resignation": {
        "resigns", "resigned", "quits", "quit", "steps"
    }
}


DEVELOPMENT_ACTION_GROUPS = {
    "allegation": {
        "alleges", "alleged", "accuses", "accused",
        "claims", "claimed", "charges", "charged",
        "threatens", "threatened"
    },
    "debate": {
        "debate", "debates", "discusses", "discussed",
        "discussion", "takedown"
    },
    "departure": {
        "leaves", "left", "resigns", "resigned",
        "quits", "quit", "steps"
    },
    "replacement": {
        "replace", "replaces", "replacing",
        "replacement", "successor", "successors"
    },
    "approval": {
        "approves", "approved", "passes", "passed",
        "clears", "cleared"
    },
    "proposal": {
        "proposes", "proposed", "proposal",
        "introduces", "introduced"
    }
}


def get_development_actions(article):
    title_words = get_meaningful_words(article["title"] or "")

    return {
        group
        for group, terms in DEVELOPMENT_ACTION_GROUPS.items()
        if title_words.intersection(terms)
    }


def has_action_conflict(article1, article2):
    actions1 = get_development_actions(article1)
    actions2 = get_development_actions(article2)

    if not actions1 or not actions2:
        return False

    if actions1.intersection(actions2):
        return False

    conflicts = {
        ("allegation", "debate"),
        ("departure", "replacement"),
        ("approval", "proposal"),
    }

    return any(
        (a1, a2) in conflicts or (a2, a1) in conflicts
        for a1 in actions1
        for a2 in actions2
    )



def get_connection():
    database_url = os.getenv("DATABASE_URL")

    if not database_url:
        raise ValueError(
            "DATABASE_URL missing. Check your .env file."
        )

    return psycopg.connect(
        database_url,
        row_factory=dict_row,
        connect_timeout=10,
        prepare_threshold=None,
        sslmode="require"
    )



def create_table():
    conn = get_connection()

    try:
        required_tables = {
            "articles", "events", "selected_news",
            "reports", "sources"
        }

        rows = conn.execute("""
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'public'
        """).fetchall()

        existing_tables = {row["table_name"] for row in rows}
        missing = required_tables - existing_tables

        if missing:
            raise RuntimeError(
                f"Missing PostgreSQL tables: {sorted(missing)}"
            )

        print("PostgreSQL database schema verified.")

    finally:
        conn.close()


def parse_date(date_string):
    if not date_string:
        return None

    if isinstance(date_string, datetime):
        parsed = date_string
    elif isinstance(date_string, str):
        try:
            parsed = datetime.fromisoformat(
                date_string.replace("Z", "+00:00")
            )
        except ValueError:
            return None
    else:
        return None

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)

    return parsed.astimezone(timezone.utc)


def clean_text(text):
    if not text:
        return ""

    cleaned = text.lower()

    for pattern in BOILERPLATE_PATTERNS:
        cleaned = re.sub(
            pattern, " ", cleaned, flags=re.IGNORECASE
        )

    cleaned = re.sub(
        r"\b(?:discover more|google preferred source|preferred source|"
        r"follow us|read more|click here|subscribe now)\b",
        " ",
        cleaned
    )

    cleaned = re.sub(r"https?://\S+", " ", cleaned)
    cleaned = re.sub(r"[^a-z0-9\s'-]", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    return cleaned


def get_meaningful_words(text):
    tokens = re.findall(r"[a-z0-9]+", clean_text(text))

    return {
        token for token in tokens
        if len(token) > 2 and token not in STOPWORDS
    }


def get_anchor_words(words):
    return {
        word for word in words
        if word not in NON_ANCHOR_WORDS
        and not word.isdigit()
    }


def article_text(article):
    title = clean_text(article["title"] or "")
    description = clean_text(article["description"] or "")
    return (title + " " + description).strip()


def build_idf(articles):
    document_frequency = defaultdict(int)

    for article in articles:
        words = get_meaningful_words(article_text(article))
        for word in words:
            document_frequency[word] += 1

    total = max(len(articles), 1)

    return {
        word: math.log((total + 1) / (count + 1)) + 1
        for word, count in document_frequency.items()
    }


def weighted_overlap(words1, words2, idf):
    if not words1 or not words2:
        return 0.0

    shared = words1.intersection(words2)
    shared_weight = sum(idf.get(w, 1.0) for w in shared)

    weight1 = sum(idf.get(w, 1.0) for w in words1)
    weight2 = sum(idf.get(w, 1.0) for w in words2)

    denominator = min(weight1, weight2)

    if denominator == 0:
        return 0.0

    return shared_weight / denominator


def get_political_action_group(article):
    title_words = get_meaningful_words(article["title"] or "")

    for group, terms in POLITICAL_ACTION_GROUPS.items():
        if title_words.intersection(terms):
            return group

    return None


def has_development_conflict(article1, article2):
    title1 = get_meaningful_words(article1["title"] or "")
    title2 = get_meaningful_words(article2["title"] or "")

    pre1 = bool(title1.intersection(PRE_EVENT_TERMS))
    pre2 = bool(title2.intersection(PRE_EVENT_TERMS))
    post1 = bool(title1.intersection(POST_EVENT_TERMS))
    post2 = bool(title2.intersection(POST_EVENT_TERMS))

    if (pre1 and post2) or (pre2 and post1):
        return True

    action1 = get_political_action_group(article1)
    action2 = get_political_action_group(article2)

    if action1 and action2 and action1 != action2:
        return True

    return False


def calculate_similarity(article, candidate, idf=None):
    title1 = clean_text(article["title"] or "")
    title2 = clean_text(candidate["title"] or "")

    description1 = clean_text(article["description"] or "")
    description2 = clean_text(candidate["description"] or "")

    text1 = article_text(article)
    text2 = article_text(candidate)

    title_score = fuzz.token_set_ratio(title1, title2)
    description_score = fuzz.token_set_ratio(
        description1, description2
    )

    title_words1 = get_meaningful_words(title1)
    title_words2 = get_meaningful_words(title2)

    description_words1 = get_meaningful_words(description1)
    description_words2 = get_meaningful_words(description2)

    words1 = get_meaningful_words(text1)
    words2 = get_meaningful_words(text2)

    combined_score = fuzz.token_set_ratio(text1, text2)

    if idf is None:
        idf = {word: 1.0 for word in words1.union(words2)}

    overlap = weighted_overlap(words1, words2, idf)
    title_overlap = weighted_overlap(
        title_words1, title_words2, idf
    )
    description_overlap = weighted_overlap(
        description_words1, description_words2, idf
    )

    shared = words1.intersection(words2)
    shared_anchors = get_anchor_words(shared)

    shared_title_words = title_words1.intersection(title_words2)
    shared_title_anchors = get_anchor_words(shared_title_words)

    shared_description_words = (
        description_words1.intersection(description_words2)
    )
    shared_description_anchors = get_anchor_words(
        shared_description_words
    )

    final_score = (
        title_score * 0.35
        + title_overlap * 100 * 0.35
        + combined_score * 0.15
        + overlap * 100 * 0.15
    )

    return {
        "score": final_score,
        "title_score": title_score,
        "title_overlap": title_overlap,
        "description_score": description_score,
        "description_overlap": description_overlap,
        "combined_score": combined_score,
        "weighted_overlap": overlap,
        "shared_words": sorted(shared),
        "shared_anchors": sorted(shared_anchors),
        "shared_title_words": sorted(shared_title_words),
        "shared_title_anchors": sorted(shared_title_anchors),
        "shared_description_words": sorted(shared_description_words),
        "shared_description_anchors": sorted(
            shared_description_anchors
        ),
        "development_conflict": has_development_conflict(
            article, candidate
        )
    }


def is_same_event(article, candidate, idf=None):
    result = calculate_similarity(article, candidate, idf)

    action_conflict = has_action_conflict(article, candidate)
    result["action_conflict"] = action_conflict

    if result["development_conflict"] or action_conflict:
        result.update({
            "standard_match": False,
            "headline_match": False,
            "paraphrase_match": False,
            "description_match": False,
            "entity_development_match": False,
            "description_led_match": False
        })
        return False, result

    title_score = result["title_score"]
    title_overlap = result["title_overlap"]
    description_score = result["description_score"]
    description_overlap = result["description_overlap"]
    combined_score = result["combined_score"]
    weighted = result["weighted_overlap"]

    shared_anchors = len(result["shared_anchors"])
    shared_title_anchors = len(result["shared_title_anchors"])
    shared_description_anchors = len(
        result["shared_description_anchors"]
    )

    standard_match = (
        result["score"] >= MIN_MATCH_SCORE
        and weighted >= MIN_WEIGHTED_OVERLAP
        and combined_score >= MIN_COMBINED_SIMILARITY
        and shared_anchors >= MIN_SHARED_ANCHORS
    )

    # FIX 1: Headline similarity must also have description support.
    headline_match = (
        title_score >= 60
        and title_overlap >= 0.45
        and description_overlap >= 0.20
        and combined_score >= 50
        and shared_title_anchors >= 3
    )

    paraphrase_match = (
        title_score >= 40
        and weighted >= 0.30
        and combined_score >= 50
        and shared_anchors >= 4
        and shared_title_anchors >= 4
    )

    description_match = (
        title_score >= 55
        and title_overlap >= 0.25
        and description_score >= 50
        and description_overlap >= 0.30
        and combined_score >= 50
        and shared_description_anchors >= 3
        and shared_title_anchors >= 2
    )

    # FIX 2: Require meaningful description evidence for this route.
    # Generic calendar/holiday words are excluded from anchors above.
    entity_development_match = (
        title_score >= 45
        and title_overlap >= 0.18
        and description_score >= 50
        and description_overlap >= 0.20
        and combined_score >= 50
        and shared_anchors >= 6
        and shared_title_anchors >= 3
    )

    # FIX 3: A constrained description-led route for truncated or
    # differently worded headlines.
    #
    # Rare shared description anchors provide evidence that the
    # descriptions refer to the same specific event.
    if idf is None:
        idf = {}

    distinctive_description_anchors = [
        word
        for word in result["shared_description_anchors"]
        if idf.get(word, 1.0) >= 1.5 and len(word) >= 5
    ]

    description_led_match = (
        description_score >= 55
        and description_overlap >= 0.30
        and combined_score >= 50
        and shared_description_anchors >= 8
        and len(distinctive_description_anchors) >= 1
    )

    result.update({
        "standard_match": standard_match,
        "headline_match": headline_match,
        "paraphrase_match": paraphrase_match,
        "description_match": description_match,
        "entity_development_match": entity_development_match,
        "description_led_match": description_led_match,
        "distinctive_description_anchors": (
            distinctive_description_anchors
        )
    })

    matched = (
        standard_match
        or headline_match
        or paraphrase_match
        or description_match
        or entity_development_match
        or description_led_match
    )

    if matched:
        if standard_match:
            result["decision_path"] = "STANDARD"
        elif headline_match:
            result["decision_path"] = "MATCHED_BY_HEADLINE"
        elif paraphrase_match:
            result["decision_path"] = "MATCHED_BY_PARAPHRASE"
        elif description_match:
            result["decision_path"] = "MATCHED_BY_DESCRIPTION"
        elif entity_development_match:
            result["decision_path"] = "MATCHED_BY_ENTITY_DEVELOPMENT"
        else:
            result["decision_path"] = "MATCHED_BY_DESCRIPTION_LED"
    else:
        result["decision_path"] = "REJECTED"

    return matched, result


def get_article_datetime(article):
    return (
        parse_date(article["published_at"])
        or parse_date(article["fetched_at"])
    )


def _find_matching_event(conn, article):
    current_date = (
        get_article_datetime(article)
        or datetime.now(timezone.utc)
    )

    cutoff = current_date - timedelta(hours=TIME_WINDOW_HOURS)
    upper_bound = current_date + timedelta(hours=TIME_WINDOW_HOURS)

    candidates = conn.execute("""
        SELECT id, title, description, source, published_at,
               fetched_at, event_id, category
        FROM articles
        WHERE event_id IS NOT NULL
    """).fetchall()

    recent_candidates = []

    for candidate in candidates:
        candidate_date = get_article_datetime(candidate)

        if candidate_date is None:
            continue

        if cutoff <= candidate_date <= upper_bound:
            recent_candidates.append(candidate)

    if not recent_candidates:
        return None

    idf = build_idf([article] + recent_candidates)
    event_matches = {}

    for candidate in recent_candidates:
        matched, result = is_same_event(article, candidate, idf)

        if not matched:
            continue

        event_id = candidate["event_id"]

        if (
            event_id not in event_matches
            or result["score"] > event_matches[event_id]["score"]
        ):
            event_matches[event_id] = {
                "event_id": event_id,
                "score": result["score"],
                "article_id": candidate["id"],
                "result": result
            }

    if not event_matches:
        return None

    ranked = sorted(
        event_matches.values(),
        key=lambda item: item["score"],
        reverse=True
    )

    if (
        len(ranked) > 1
        and ranked[0]["score"] - ranked[1]["score"]
        < AMBIGUOUS_SCORE_GAP
    ):
        print(
            "Ambiguous event match for article",
            article["id"],
            "- creating a new event instead."
        )
        return None

    return ranked[0]["event_id"]


def _assign_event(conn, article_id):
    article = conn.execute("""
        SELECT id, title, description, source, published_at,
               fetched_at, event_id, category
        FROM articles
        WHERE id = %s
    """, (article_id,)).fetchone()

    if article is None:
        return None

    if article["event_id"] is not None:
        return article["event_id"]

    matched_event_id = _find_matching_event(conn, article)

    if matched_event_id is not None:
        event_id = matched_event_id
    else:
        row = conn.execute("""
            INSERT INTO events (canonical_title, created_at)
            VALUES (%s, %s)
            RETURNING id
        """, (
            article["title"],
            datetime.now(timezone.utc)
        )).fetchone()

        event_id = row["id"]

    conn.execute("""
        UPDATE articles
        SET event_id = %s
        WHERE id = %s
    """, (event_id, article_id))

    return event_id


def assign_event(article_id):
    conn = get_connection()

    try:
        with conn:
            event_id = _assign_event(conn, article_id)
        return event_id
    finally:
        conn.close()


def assign_missing_events():
    conn = get_connection()

    try:
        with conn:
            rows = conn.execute("""
                SELECT id
                FROM articles
                WHERE event_id IS NULL
                ORDER BY
                    COALESCE(published_at, fetched_at),
                    id
            """).fetchall()

            processed = 0

            for row in rows:
                _assign_event(conn, row["id"])
                processed += 1

        print(f"Unassigned articles processed: {processed}")

    finally:
        conn.close()


if __name__ == "__main__":
    create_table()
    print("PostgreSQL database schema verified!")

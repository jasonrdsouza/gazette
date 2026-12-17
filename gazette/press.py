import dataclasses
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import List, Set, Tuple, Any
import json
from pathlib import Path
import feedparser

SUMMARY_LOWER_WORD_LIMIT = 20
SUMMARY_UPPER_WORD_LIMIT = 200


@dataclass
class Article:
    title: str
    source: str
    publishedAt: date
    link: str
    summary: str
    content: List[str]

    def __repr__(self):
        return f"Article(title={self.title}, source={self.source}, publishedAt={self.publishedAt}, link={self.link}, summaryWords={self.summaryWordLength()}, contentWords={self.contentWordLength()})"

    def stringToWords(self, string) -> List[str]:
        return string.split()

    def summaryWordLength(self) -> int:
        return len(self.stringToWords(self.summary))

    def contentWordLength(self) -> int:
        return sum(len(self.stringToWords(c)) for c in self.content)

    def __post_init__(self):
        # try to intelligently generate a reasonable article summary
        summaryWords = self.stringToWords(self.summary)
        contentWords = [word for c in self.content for word in self.stringToWords(c)]

        if SUMMARY_LOWER_WORD_LIMIT < len(summaryWords) < SUMMARY_UPPER_WORD_LIMIT:
            # if summary is between the word limits, use it
            self.summary = " ".join(summaryWords)
        elif len(summaryWords) >= SUMMARY_UPPER_WORD_LIMIT:
            # if summary is larger than the upper word limit, use it trimmed to the upper limit
            self.summary = " ".join(summaryWords[:SUMMARY_UPPER_WORD_LIMIT])
        elif SUMMARY_LOWER_WORD_LIMIT < len(contentWords) < SUMMARY_UPPER_WORD_LIMIT:
            # if content is between the word limits, use it
            self.summary = " ".join(contentWords)
        elif len(contentWords) >= SUMMARY_UPPER_WORD_LIMIT:
            # if content is larger than the upper word limit, use it trimmed to the upper limit
            self.summary = " ".join(contentWords[:SUMMARY_UPPER_WORD_LIMIT])
        elif len(contentWords) > len(summaryWords):
            # if content is longer than summary, use it
            self.summary = " ".join(contentWords)
        else:
            # do nothing, staying with the existing summary
            pass


@dataclass
class Edition:
    publishDate: date
    lookbackDays: int
    articles: List[Article]

    def __repr__(self):
        return f"Edition(publishedDate={self.publishDate}, lookbackDays={self.lookbackDays}, numArticles={len(self.articles)})"

    def headlines(self):
        return [(a.source, a.publishedAt, a.title) for a in self.articles]

    def toJson(self):
        return json.dumps(self, cls=EditionEncoder)

    def writeFile(self, path="editions"):
        p = Path(path)
        fullpath = p.joinpath(f"{self.publishDate.strftime('%Y%m%d')}.json")
        with fullpath.open(mode="w") as f:
            json.dump(self, f, cls=EditionEncoder, sort_keys=True, indent=4)


class EditionEncoder(json.JSONEncoder):
    def default(self, obj):
        if isinstance(obj, date):
            return obj.isoformat()
        elif dataclasses.is_dataclass(obj):
            return dataclasses.asdict(obj)

        return super().default(obj)


# feedparser only populates the `*_parsed` struct_time when it recognizes the
# date format, so a feed with a malformed date (eg. a literal "Invalid Date")
# still has the `published` key, but a None alongside it.
def entry_date(entry: Any, key: str) -> Any:
    parsed = entry.get(f"{key}_parsed")
    if parsed is None:
        return None
    return date(parsed.tm_year, parsed.tm_mon, parsed.tm_mday)


# A feed that yields nothing is usually broken rather than merely quiet (moved
# URL, dead domain, unreachable host), but it fails silently otherwise, so say
# so along with whatever reason feedparser managed to capture.
def empty_feed_reason(fetched: Any) -> str:
    status = getattr(fetched, "status", None)
    if status is not None and status != 200:
        return f"HTTP {status}"

    exc = getattr(fetched, "bozo_exception", None)
    if exc is not None:
        return f"{type(exc).__name__}: {exc}"

    return "no entries returned"


def parse_feed(source_name: str, url: str) -> Tuple[List[Article], List[Any]]:
    articles: List[Article] = []
    skipped: List[Any] = []
    fetched = feedparser.parse(url)
    if not fetched.entries:
        print(f"WARNING: feed {source_name} ({url}) is empty: {empty_feed_reason(fetched)}")
    for entry in fetched.entries:
        published_at = entry_date(entry, "published") or entry_date(entry, "updated")
        if published_at is None:
            skipped.append(entry)
            continue

        articles.append(
            Article(
                title=entry.get("title", "Untitled"),
                source=source_name,
                publishedAt=published_at,
                link=entry.get("link", ""),
                summary=entry.get("summary", ""),
                content=[c.value for c in entry.get("content", [])],
            )
        )
    return articles, skipped


def article_key(article: Article) -> str:
    # The link is the most stable identifier a feed gives us; fall back to
    # source+title for the rare entry without one.
    return article.link or f"{article.source}::{article.title}"


# Collects the keys of every article already published in an edition dated in
# [since, before). Editions on or after `before` are ignored so that re-running
# a given day regenerates that edition rather than deduping against itself.
def previously_published(since: date, before: date, path="editions") -> Set[str]:
    seen: Set[str] = set()
    for f in Path(path).glob("*.json"):
        try:
            fileDate = datetime.strptime(f.stem, "%Y%m%d").date()
        except ValueError:
            continue
        if not (since <= fileDate < before):
            continue
        with f.open() as fh:
            for a in json.load(fh).get("articles", []):
                seen.add(a.get("link") or f"{a.get('source')}::{a.get('title')}")
    return seen


class Press:
    def __init__(self, editionDate: date, feeds, alreadyPublished: Set[str] = frozenset()):
        self.editionDate = editionDate
        self.feeds = feeds
        self.alreadyPublished = alreadyPublished

    # pulls content from rss feeds
    def fetchArticles(self) -> List[Article]:
        articles: List[Article] = []
        for name, url in self.feeds.items():
            feed_articles, skipped = parse_feed(name, url)
            articles.extend(feed_articles)
            for entry in skipped:
                print(
                    f"No usable published/ updated date for feed {name}, entry {entry.get('title', 'Untitled')}... SKIPPING"
                )

        return articles

    # An article is published if it was written within the lookback window and
    # hasn't already appeared in a previous edition.
    #
    # The window needs to be wider than one day because many feeds only carry a
    # date (no time) and that date is often earlier than when the entry actually
    # shows up in the feed (eg. a post dated Nov 28 that goes live on the evening
    # of Nov 29, after that morning's run). With a 1-day window such posts fall
    # between editions and are never published; the dedupe against prior
    # editions is what lets us widen the window without repeating articles.
    #
    # In the future, I may include more filtering criteria based on topics, etc.
    def shouldPublish(self, lookbackDays: int, article: Article) -> bool:
        return (
            article.publishedAt <= self.editionDate
            and (self.editionDate - article.publishedAt) < timedelta(days=lookbackDays)
            and article_key(article) not in self.alreadyPublished
        )

    # constructs a JSON "edition" payload which the frontend gazette
    # can parse/ display. Output file should include the date in the filename
    def constructEdition(self, articles: List[Article], lookbackDays=1) -> Edition:
        articlesToPublish: List[Article] = []
        keys: Set[str] = set()
        for a in articles:
            # also guards against a feed listing the same entry twice
            if self.shouldPublish(lookbackDays, a) and article_key(a) not in keys:
                keys.add(article_key(a))
                articlesToPublish.append(a)
        return Edition(self.editionDate, lookbackDays, articlesToPublish)

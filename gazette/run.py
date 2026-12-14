from .sources import PUBLIC_FEEDS
from .press import Press, previously_published
from datetime import date, timedelta

# How far back each daily edition looks for articles. Wider than a day so that
# entries which appear in a feed after their stated date still get picked up;
# anything already in a previous edition is skipped.
DAILY_LOOKBACK_DAYS = 30


def daterange(start_date, end_date, dayIncrement=1):
    current_date = start_date
    while current_date <= end_date:
        yield current_date
        current_date += timedelta(days=dayIncrement)


def backfillEditions(articles, start_date, end_date, editionDays=7):
    for d in daterange(start_date, end_date, editionDays):
        press = Press(d, PUBLIC_FEEDS)
        edition = press.constructEdition(articles, lookbackDays=editionDays)
        edition.writeFile()


# IPython helpers:
#
# %load_ext autoreload
# %autoreload 2
# from datetime import date, timedelta
# from gazette import Press
# from gazette.sources import PUBLIC_FEEDS

if __name__ == "__main__":
    yesterday = date.today() - timedelta(days=1)
    alreadyPublished = previously_published(yesterday - timedelta(days=DAILY_LOOKBACK_DAYS), yesterday)
    press = Press(yesterday, PUBLIC_FEEDS, alreadyPublished)
    articles = press.fetchArticles()
    edition = press.constructEdition(articles, lookbackDays=DAILY_LOOKBACK_DAYS)
    edition.writeFile()

"""Top 10 on the home page: the best-rated titles the provider added recently, changing with what is new."""
import importlib
import unittest

# Set up the temporary app folder before importing app.
importlib.import_module("tests")
import app

DAY = 86400
NOW = 1_800_000_000


def film(n, rating, days_ago=None):
    item = {"id": f"m{n}", "kind": "movie", "title": f"Film {n}", "rating": rating}
    if days_ago is not None:
        item["added"] = NOW - days_ago * DAY
    return item


def best(items):
    return sorted(items, key=lambda i: -app.score(i))


class Top10(unittest.TestCase):
    def test_recent_films_first_even_with_a_lower_rating(self):
        old_classics = [film(i, 9.5, days_ago=400) for i in range(10)]
        new = [film(100 + i, 7.0 + i / 10, days_ago=i * 5) for i in range(8)]
        titles, days = app.recent_top(best(old_classics + new), NOW)
        self.assertEqual(days, 60)
        self.assertEqual([t["id"] for t in titles], [f"m{100 + i}" for i in range(7, -1, -1)][:len(titles)])
        self.assertTrue(all(t["added"] >= NOW - 60 * DAY for t in titles))

    def test_at_most_ten_sorted_by_rating(self):
        new = [film(i, 5 + (i % 7) / 2, days_ago=i) for i in range(30)]
        titles, _ = app.recent_top(best(new), NOW)
        self.assertEqual(len(titles), 10)
        ratings = [app.score(t) for t in titles]
        self.assertEqual(ratings, sorted(ratings, reverse=True))

    def test_few_new_films_looks_further_back(self):
        items = [film(i, 8, days_ago=30) for i in range(2)] + [film(10 + i, 7, days_ago=100) for i in range(5)]
        titles, days = app.recent_top(best(items), NOW)
        self.assertEqual(days, 120)
        self.assertEqual(len(titles), 7)

    def test_no_dates_falls_back_to_best_overall(self):
        items = [film(i, 6 + i / 10) for i in range(15)]
        titles, days = app.recent_top(best(items), NOW)
        self.assertEqual(days, 0)
        self.assertEqual(titles[0]["id"], "m14")
        self.assertEqual(len(titles), 10)

    def test_unrated_films_never_in_the_top(self):
        items = [film(i, 0, days_ago=1) for i in range(20)] + [film(50, 7, days_ago=2)]
        titles, _ = app.recent_top(best(items), NOW)
        self.assertEqual([t["id"] for t in titles], ["m50"])


if __name__ == "__main__":
    unittest.main()

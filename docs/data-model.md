# Data model


One wide `films` table. DuckDB `LIST` columns mean `list_contains(genres,
'Horror')` and `UNNEST(genres)` work directly, with no string splitting:

```sql
SELECT genre, count(*) FROM (SELECT unnest(genres) AS genre FROM films WHERE watched)
GROUP BY 1 ORDER BY 2 DESC;
```

Watch history lives in a separate `diary_entries` table, one row per viewing,
because a film can be watched more than once and each viewing carries its own
date, rating and tags. That is what makes viewing streaks, rating drift and
year-in-review answerable at all. Rolled-up counts come from the
`film_watch_stats` view, so they can never disagree with the rows beneath them.

People have tables of their own. `people` holds one row per person, keyed
by TMDB's person id — gender, birthday, birthplace, other names — and
`film_credits` holds one row per part a person played in a film, under a
plain role such as `director`, `writer`, `composer` or `actor`. A name alone
cannot do this: a person's birthday belongs to them rather than to each
film, and two people can share a name.

```sql
SELECT p.name, count(*) AS films, round(avg(f.my_rating), 2) AS avg_rating
FROM film_credits c
JOIN people p USING (person_id)
JOIN films f USING (tmdb_id)
WHERE c.role = 'director' AND p.gender = 'female' AND f.watched
GROUP BY p.person_id, p.name ORDER BY films DESC;
```

Only the ten leading cast and a chosen set of crew roles are kept. Gender,
birthday and birthplace have gaps, thicker for crew and for films outside
English, and a missing value means unknown — so a filter on them quietly
leaves those people out. The name lists on `films` (`directors`, `writers`,
...) stay as the quick path, built from the same credits.

Also stored: `lists` and `list_entries` (with positions, so ranked lists
survive a round trip), a one-row `profile`, and `film_identity` — the resolution
cache that keeps Letterboxd lookups down to one per film.

Your email address, which appears in Letterboxd's `profile.csv`, is
deliberately not stored. One user per database file.


## How RSS and exports fit together

`staging_rss` retains feed viewings across enrichment runs. Summer matches
a feed item to the diary by film id and viewing date. This keeps the
export's tags and logging date when the feed supplies a review or rating.
An export replaces feed entries through the latest **logging date** in
its diary, including viewings subsequently corrected or deleted. The
viewing date may be much earlier for a backdated watch. A matching film
and viewing date also lets the export take over when the clocks differ.

If an export row on the same viewing date is still unresolved, Summer
keeps the feed viewing until it can reconcile the two. Once the film is
resolved, enrichment uses the matching export row exactly once. Importing
without `diary.csv` does not retire feed entries.

The cutoff has day precision. If you export, log another film later that
same day, sync and then import that export, the rebuild can drop the new
entry when the diary cutoff is that day. The next `summer sync` restores
it while it is still in the feed.

Newer feed items and items without a logging date survive unless matched.
Their historical ratings stay with the viewing. An explicit film rating
in the export takes precedence over ratings from earlier syncs. Only likes
synced after the diary import can add to the exported likes. A subsequent
sync can supply a new rating. Multiple logs of the same film on the same
day cannot be distinguished by the feed matching rule.

If the last logged viewing was removed, the remaining dates may not show
how recent the export is. See [replacing RSS history](using-the-cli.md#replacing-rss-history).

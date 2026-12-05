# Venetian Nail Spa · Daily Nail Posts

Every day at **9 AM, 12 PM, and 6 PM Pacific** this app:
1. Creates a luxury 9:16 nail image (long almond/stiletto nails, gold chrome "stained glass" art, crystals) that changes with the season and upcoming holidays
2. Writes an Instagram caption with exactly 5 hashtags
3. Posts it to Instagram: a 4:5 feed post with the caption, plus the full 9:16 image as a Story
4. Shares the feed image and Story to the Venetian Nail Spa Facebook Page when enabled
5. Saves everything to the gallery page (copy the caption or save images from your phone)

GitHub Actions checks twice an hour from 8 AM through 11:37 PM Pacific and can prepare a post up to 30 minutes early. A later same-day run can recover a missed slot. Each run handles one slot, with priority for the next imminent slot and then the most recently due slot. Previous days are left alone. Live publishing runs from the default branch.

Look for `READY`, `WAITING`, `PUBLISHED`, `SKIPPED`, and `FAILED` in the Actions logs. If a Meta request has an unknown outcome, the gallery record keeps that destination in `publication_pending`. Check that account before clearing the entry or recording the remote post ID.

## Where things are
| What | Where |
|---|---|
| Gallery | `https://<your-github-name>.github.io/vns-daily-nails/` |
| Make a post now / test | GitHub → Actions → "Nail Posts (9 AM + 12 PM + 6 PM)" → Run workflow |
| Secrets | GitHub → Settings → Secrets and variables → Actions |

## Secrets
| Name | What it is |
|---|---|
| `OPENAI_API_KEY` | OpenAI key (images + captions) |
| `GALLERY_PASSCODE` | Passcode for the gallery page (optional) |
| `IG_USER_ID` | Optional (defaults to "me") |
| `IG_ACCESS_TOKEN` | Instagram token from the Meta app dashboard (renewed automatically, stored encrypted in secure/) |

Optional variable: `POST_STORY` = `0` to stop the Story post.

## Files
- `generate.py`: seasons, holidays, design recipes, image + caption
- `publish.py`: posts to Instagram and Facebook and saves a receipt for each destination
- `.github/workflows/daily.yml`: the schedule
- `docs/`: gallery page, images and `posts.json` history (used to avoid repeat designs)

Images are AI-generated design inspiration.

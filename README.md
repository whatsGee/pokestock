# PokéStock

A self-hosted monitor that tracks Pokémon card stock and alerts you when something comes back. It runs on your own computer with a web dashboard.

![Dashboard running on sample data](docs/dashboard.png)

## Why I made it

I collect Pokémon cards, and restocks sell out fast. I wanted one place to see what's in stock online and nearby, with alerts for the stores I care about.

## What it does

- Shows online and in-store stock on one dashboard
- Sends restock alerts to Discord or to your phone through ntfy
- Keeps a history and learns which day and hour a store usually restocks, then checks more often around that time
- Checks sold-out items more often than items already in stock
- Slows down when a site says it's getting too many requests
- Holds back repeat alerts when an item flips in and out of stock

## Where the data comes from

- **Best Buy** through its official API (needs a free key)
- **Card shops on Shopify** through their public product feed
- **Demo mode** with made-up products, so you can try it without a key

Check a store's terms before adding it, and keep the check times reasonable.

## Try it

You need Python 3.10 or newer. Demo mode sends no requests to any store.

**Windows:** double-click `run-demo.bat`

**Mac or Linux:** `DEMO=1 ./run.sh`

The dashboard is at http://localhost:8787. If the page opens before the app is ready, refresh it.

To use real data, start `run.bat` or `./run.sh`, then add a Best Buy key or a card shop in Settings.

## How it's built

Python, FastAPI, SQLite, and a plain HTML and JavaScript dashboard.

| File | Job |
| --- | --- |
| `app/engine.py` | Runs each source on its own schedule and decides when to alert |
| `app/state.py` | Saves current stock, history, and alerts, and only writes when something changes |
| `app/report.py` | Finds restock patterns in the history |
| `app/notify.py` | Sends alerts in the background so checks aren't delayed |
| `app/sources/` | One file per data source |
| `app/web.py` | Dashboard and API |

Run the tests with:

```
pip install -r requirements.txt pytest
python -m pytest
```

## Limits

- The dashboard has no login, so it only listens on your own computer.
- The Best Buy and Shopify code is tested with sample responses. The automated tests don't call the live services.
- It sends alerts. It doesn't buy anything.

## Built with AI

I came up with the idea, set the requirements, and tested it as I went. Most of the code was written with Claude.

Not affiliated with Pokémon, Best Buy, or Shopify.

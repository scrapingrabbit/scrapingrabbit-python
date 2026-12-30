# scrapingrabbit

Python client for the [ScrapingRabbit](https://scrapingrabbit.com) web data API: YouTube transcripts and comments, TikTok, Instagram, X, Amazon, Google and SEO data as JSON.

- One method per API endpoint, generated from the API's [OpenAPI file](https://scrapingrabbit.com/openapi.json). A scheduled release adds new endpoints as they ship; `scrapingrabbit.ENDPOINTS` lists the ones in your version.
- Sync and async clients. Rate limits (`429`) and server errors are retried; refusals are not. When the API says how long to wait (`Retry-After`), the client waits exactly that long, or raises at once if it is more than 60 seconds. Pass `max_retries=0` to never wait.
- You pay only for successful calls. Failed calls are free, and so is a 404 (not found). A successful call with an empty result, such as a profile without posts, is charged like any other. So retrying a failed call is safe.
- New accounts get 1,000 free credits and a first key, no card needed: [scrapingrabbit.com/login](https://scrapingrabbit.com/login).

## Install

```bash
pip install scrapingrabbit
```

## Use

```python
from scrapingrabbit import ScrapingRabbit, ScrapingRabbitError

client = ScrapingRabbit()  # reads SCRAPINGRABBIT_API_KEY, or pass api_key="sr_live_..."

try:
    transcript = client.youtube_transcript(url="https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    print(transcript["language"], len(transcript["transcript"]), "lines")
except ScrapingRabbitError as error:
    print(error.code, error.message)  # for example UPSTREAM_NOT_FOUND when a video has no captions
```

Async:

```python
import asyncio
from scrapingrabbit import AsyncScrapingRabbit

async def main():
    async with AsyncScrapingRabbit() as client:
        print(await client.tiktok_username_checker(username="example"))

asyncio.run(main())
```

Comments come one page at a time. Pass the token from the previous answer to get the next page:

```python
page = client.youtube_comment_extractor(url=video_url)
more = client.youtube_comment_extractor(url=video_url, next_page_token=page["pagination"]["next_page_token"])
```

A parameter whose API name is a Python keyword takes a trailing underscore: `client.forexfactory_calendar(from_="2026-12-01")`.

## Errors

`ScrapingRabbitError` has `.code` (for example `RATE_LIMITED`, `PAYMENT_REQUIRED`, `INVALID_PARAMETERS`), `.message`, `.status` and `.retry_after`. The full list is in the [docs](https://scrapingrabbit.com/docs).

## Also available

[Node.js client](https://github.com/scrapingrabbit/scrapingrabbit-node) · [MCP server](https://github.com/scrapingrabbit/scrapingrabbit-mcp) · [Agent skill](https://github.com/scrapingrabbit/scrapingrabbit-skills) · [Examples](https://github.com/scrapingrabbit/scrapingrabbit-examples) · [LangChain](https://github.com/scrapingrabbit/langchain-scrapingrabbit) · [LlamaIndex](https://github.com/scrapingrabbit/llama-index-tools-scrapingrabbit) · [CrewAI](https://github.com/scrapingrabbit/crewai-scrapingrabbit) · [n8n and LangChain.js](https://github.com/scrapingrabbit/scrapingrabbit-integrations)

## Develop

```bash
python scripts/generate.py            # refresh scrapingrabbit/_methods.py from the live OpenAPI file
python -m unittest discover -s tests  # runs the client against a fake API
```

## License

MIT

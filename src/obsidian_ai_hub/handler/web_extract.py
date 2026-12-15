from __future__ import annotations

import argparse
import json
import logging

from langchain_core.tools import tool
from pydantic import BaseModel, Field

from obsidian_ai_hub.web_extract import WebExtractError, extract_web_pages

logger = logging.getLogger(__name__)


class WebExtractInput(BaseModel):
    """Input for web extraction."""

    urls: list[str] = Field(
        description="A list of URL strings to extract content from. Maximum 20 URLs at once."
    )


@tool(args_schema=WebExtractInput)
def web_extract(urls: list[str]) -> str:
    """
    Extract the main content from specific web pages.

    Use this when you already have one or more relevant URLs and need the actual page content rather than search snippets.
    Examples: reading official docs, confirming numbers or dates, checking requirements or limitations, verifying claims, or summarizing a specific page.

    Usually use web_search first to discover candidate pages, then use web_extract only for the most relevant URLs.
    Do not use this tool for broad web discovery.

    Args:
        urls: A list of URL strings to extract content from. Maximum 20 URLs at once.
    """
    try:
        result = extract_web_pages(urls)
    except WebExtractError as exc:
        if exc.code == "external_access_blocked":
            raise
        logger.warning("Web extract failed: %s", exc)
        return json.dumps(
            {"error": str(exc), "code": exc.code}, ensure_ascii=False
        )
    except Exception as exc:
        logger.exception("Web extract failed")
        return json.dumps({"error": str(exc)}, ensure_ascii=False)

    if not result.results:
        details = "; ".join(
            f"{item.url}: {item.error}" for item in result.failed_results if item.error
        )
        message = "No extracted results found"
        if details:
            message = f"{message}: {details}"
        return json.dumps({"error": message}, ensure_ascii=False)
    return json.dumps(result.raw_payload, ensure_ascii=False)


def main(url: str | None = None) -> str:
    if url is None:
        parser = argparse.ArgumentParser(description="Run a Tavily Extract")
        parser.add_argument("url", help="抽出したいURL (1件)")
        args = parser.parse_args()
        url = args.url

    return web_extract.invoke({"urls": [url]})


if __name__ == "__main__":
    main()

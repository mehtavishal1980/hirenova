"""
Web research client for HireNova agents.

Provides search and page-fetch as plain Python functions that any agent
can import directly — no MCP scaffolding required.

Search backend: DuckDuckGo HTML (free, no API key).
Page fetch: requests + BeautifulSoup.

Also exports the Anthropic tool definitions for search_web and fetch_page
so research agents can hand them to Claude for tool-use loops.
"""
import logging
import re
from typing import Optional
from urllib.parse import parse_qs, unquote, urlparse

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )
}
_REQUEST_TIMEOUT = 8  # seconds


# ──────────────────────────────────────────
# Search
# ──────────────────────────────────────────

def search_web(query: str, max_results: int = 8) -> dict:
    """
    Search the web via DuckDuckGo HTML and return ranked snippets.

    Args:
        query:       Search string.
        max_results: Upper bound on results returned (1–20).

    Returns:
        {
            "query":   str,
            "count":   int,
            "results": [{"title": str, "url": str, "snippet": str}, ...]
        }
        On any error returns count=0 with an "error" key.
    """
    url = f"https://html.duckduckgo.com/html/?q={requests.utils.quote(query)}"
    try:
        resp = requests.get(url, headers=_HEADERS, timeout=_REQUEST_TIMEOUT)
        resp.raise_for_status()
    except Exception as exc:
        logger.warning("[WebClient] search_web failed for %r: %s", query, exc)
        return {"query": query, "count": 0, "results": [], "error": str(exc)}

    soup = BeautifulSoup(resp.text, "html.parser")
    results = []

    for r in soup.find_all("div", class_="result", limit=max_results):
        title_tag = r.find("a", class_="result__a")
        snippet_tag = r.find("a", class_="result__snippet")
        if not title_tag:
            continue

        raw_url = title_tag.get("href", "")
        # Unwrap DuckDuckGo redirect
        if "uddg=" in raw_url:
            try:
                parsed = parse_qs(urlparse(raw_url).query)
                raw_url = unquote(parsed.get("uddg", [raw_url])[0])
            except Exception:
                pass

        results.append({
            "title": title_tag.get_text(strip=True),
            "url": raw_url,
            "snippet": snippet_tag.get_text(strip=True) if snippet_tag else "",
        })

    return {"query": query, "count": len(results), "results": results}


# ──────────────────────────────────────────
# Page fetch
# ──────────────────────────────────────────

def fetch_page(url: str, max_length: int = 4000) -> dict:
    """
    Download a web page and return clean plain-text content.

    Strips scripts, styles, nav, footer, header and aside elements.
    Caps content at max_length characters to keep LLM context sane.

    Returns:
        {
            "url":       str,
            "title":     str,
            "content":   str,
            "truncated": bool
        }
        On error returns content="" with an "error" key.
    """
    try:
        resp = requests.get(url, headers=_HEADERS, timeout=_REQUEST_TIMEOUT)
        resp.raise_for_status()
    except Exception as exc:
        logger.warning("[WebClient] fetch_page failed for %s: %s", url, exc)
        return {"url": url, "title": "", "content": "", "truncated": False, "error": str(exc)}

    soup = BeautifulSoup(resp.text, "html.parser")

    # Remove boilerplate
    for tag in soup(["script", "style", "nav", "footer", "header", "aside", "noscript"]):
        tag.decompose()

    title = soup.title.string.strip() if soup.title and soup.title.string else ""
    text = soup.get_text(separator="\n", strip=True)

    # Collapse excessive blank lines
    text = re.sub(r"\n{3,}", "\n\n", text)

    truncated = len(text) > max_length
    return {
        "url": url,
        "title": title,
        "content": text[:max_length],
        "truncated": truncated,
    }


# ──────────────────────────────────────────
# Anthropic tool definitions
#
# Pass RESEARCH_TOOLS to _call_llm(tools=...)
# so Claude can call search_web and fetch_page
# inside a tool-use agentic loop.
# ──────────────────────────────────────────

RESEARCH_TOOLS = [
    {
        "name": "search_web",
        "description": (
            "Search the web using DuckDuckGo. Returns titles, URLs, and snippets "
            "for the top results. Use this to find information about companies, "
            "people, recent news, job postings, funding rounds, and industry context."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search query string",
                },
                "max_results": {
                    "type": "integer",
                    "description": "Number of results to return (default 8, max 15)",
                    "default": 8,
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "fetch_page",
        "description": (
            "Fetch a web page and return its clean text content. Use this after "
            "search_web to read the full content of a specific page — for example "
            "a company About page, LinkedIn profile, or news article."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "Full URL of the page to fetch",
                },
                "max_length": {
                    "type": "integer",
                    "description": "Max characters to return (default 4000)",
                    "default": 4000,
                },
            },
            "required": ["url"],
        },
    },
]


def execute_research_tool(tool_name: str, tool_input: dict) -> dict:
    """
    Route a tool call from Claude's tool-use loop to the right function.

    Args:
        tool_name:  "search_web" or "fetch_page"
        tool_input: The input dict Claude provided

    Returns:
        Result dict (always a dict, never raises).
    """
    try:
        if tool_name == "search_web":
            return search_web(
                query=tool_input["query"],
                max_results=tool_input.get("max_results", 8),
            )
        if tool_name == "fetch_page":
            return fetch_page(
                url=tool_input["url"],
                max_length=tool_input.get("max_length", 4000),
            )
        return {"error": f"Unknown research tool: {tool_name}"}
    except Exception as exc:
        logger.error("[WebClient] execute_research_tool error: %s", exc)
        return {"error": str(exc)}

"""
Web Research MCP Server
Tools: search_web, fetch_page, search_arxiv, extract_content
Zero cost - uses DuckDuckGo (free) + BeautifulSoup + arXiv public API.
"""
import json
import requests
from bs4 import BeautifulSoup
from urllib.parse import unquote, urlparse, parse_qs
import xml.etree.ElementTree as ET


class WebResearchMCP:
    """MCP server that gives agents web research capabilities."""

    def __init__(self):
        pass

    def get_tool_definitions(self):
        """
        Returns tool definitions in Claude's tool-use format.
        The agent_runtime sends these to Claude so it knows what tools
        are available and how to call them.
        """
        return [
            {
                "name": "search_web",
                "description": (
                    "Search the web using DuckDuckGo. Returns titles, URLs, "
                    "and snippets for top results. Use this to find current "
                    "information about companies, people, news, or any topic."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Search query"
                        },
                        "max_results": {
                            "type": "integer",
                            "description": "Number of results (default: 8)",
                            "default": 8
                        },
                    },
                    "required": ["query"]
                }
            },
            {
                "name": "fetch_page",
                "description": (
                    "Fetch a web page and extract its main text content. "
                    "Strips HTML, scripts, and styles. Use this after "
                    "search_web to read the full content of a specific page."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "url": {
                            "type": "string",
                            "description": "URL to fetch"
                        },
                        "max_length": {
                            "type": "integer",
                            "description": "Max characters to return (default: 5000)",
                            "default": 5000
                        },
                    },
                    "required": ["url"]
                }
            },
            {
                "name": "search_arxiv",
                "description": (
                    "Search academic papers on arXiv. Great for finding "
                    "research on AI, machine learning, computer science, "
                    "physics, and mathematics."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Search query for academic papers"
                        },
                        "max_results": {
                            "type": "integer",
                            "description": "Number of papers (default: 5)",
                            "default": 5
                        },
                    },
                    "required": ["query"]
                }
            },
            {
                "name": "extract_content",
                "description": (
                    "Extract structured data from a web page including "
                    "title, headings, links, and metadata. Use this to "
                    "understand the structure of a page."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "url": {
                            "type": "string",
                            "description": "URL to analyze"
                        },
                    },
                    "required": ["url"]
                }
            },
        ]

    def execute(self, tool_name, params):
        """Route a tool call to the right method."""
        try:
            if tool_name == "search_web":
                return self._search_web(params)
            elif tool_name == "fetch_page":
                return self._fetch_page(params)
            elif tool_name == "search_arxiv":
                return self._search_arxiv(params)
            elif tool_name == "extract_content":
                return self._extract_content(params)
            else:
                return {"error": f"Unknown tool: {tool_name}"}
        except Exception as e:
            return {"error": str(e)}

    def _search_web(self, params):
        """
        Search the web using DuckDuckGo HTML fallback.
        More reliable from cloud environments than the API.
        """
        try:
            query = params["query"]
            max_results = params.get("max_results", 8)
            url = f"https://html.duckduckgo.com/html/?q={query}"
            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
            }
            resp = requests.get(url, headers=headers, timeout=15)
            soup = BeautifulSoup(resp.text, "html.parser")

            results = []
            for r in soup.find_all("div", class_="result", limit=max_results):
                title_tag = r.find("a", class_="result__a")
                snippet_tag = r.find("a", class_="result__snippet")
                if title_tag:
                    raw_url = title_tag.get("href", "")
                    # Extract real URL from DuckDuckGo redirect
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
            return {
                "query": query,
                "count": len(results),
                "results": results,
            }
        except Exception as e:
            return {
                "query": params["query"],
                "count": 0,
                "results": [],
                "error": f"Search failed: {str(e)}"
            }
            
    def _fetch_page(self, params):
        """
        Download a web page and extract clean text.
        Strips out all HTML, JavaScript, CSS, navigation, footers, etc.
        This is what powers: "Read that article for me"
        """
        headers = {"User-Agent": "AgentStudio/1.0 (Research Bot)"}
        resp = requests.get(params["url"], headers=headers, timeout=15)
        resp.raise_for_status()

        soup = BeautifulSoup(resp.text, "html.parser")

        # Remove non-content elements
        for tag in soup(["script", "style", "nav", "footer", "header", "aside"]):
            tag.decompose()

        text = soup.get_text(separator="\n", strip=True)
        max_len = params.get("max_length", 5000)

        return {
            "url": params["url"],
            "title": soup.title.string if soup.title else "",
            "content": text[:max_len],
            "length": len(text),
            "truncated": len(text) > max_len,
        }

    def _search_arxiv(self, params):
        """
        Search arXiv's public API for academic papers.
        Free, no API key needed. Returns title, authors, summary, URL.
        """
        query = params["query"].replace(" ", "+")
        max_results = params.get("max_results", 5)
        url = (
            f"http://export.arxiv.org/api/query"
            f"?search_query=all:{query}"
            f"&start=0&max_results={max_results}"
            f"&sortBy=relevance"
        )

        resp = requests.get(url, timeout=15)
        root = ET.fromstring(resp.content)
        ns = {"atom": "http://www.w3.org/2005/Atom"}

        papers = []
        for entry in root.findall("atom:entry", ns):
            papers.append({
                "title": entry.find("atom:title", ns).text.strip(),
                "summary": entry.find("atom:summary", ns).text.strip()[:500],
                "authors": [
                    a.find("atom:name", ns).text
                    for a in entry.findall("atom:author", ns)
                ],
                "published": entry.find("atom:published", ns).text[:10],
                "url": entry.find("atom:id", ns).text,
            })

        return {
            "query": params["query"],
            "count": len(papers),
            "papers": papers,
        }

    def _extract_content(self, params):
        """
        Extract structured data from a web page:
        title, headings, links, and meta description.
        Useful for understanding a company's website structure.
        """
        headers = {"User-Agent": "AgentStudio/1.0 (Research Bot)"}
        resp = requests.get(params["url"], headers=headers, timeout=15)
        soup = BeautifulSoup(resp.text, "html.parser")

        # Get meta description
        meta_tag = soup.find("meta", attrs={"name": "description"})
        meta_desc = meta_tag.get("content", "") if meta_tag else ""

        return {
            "url": params["url"],
            "title": soup.title.string if soup.title else "",
            "headings": [
                {"level": tag.name, "text": tag.get_text(strip=True)}
                for tag in soup.find_all(["h1", "h2", "h3"])[:20]
            ],
            "links": [
                {"text": a.get_text(strip=True), "href": a.get("href", "")}
                for a in soup.find_all("a", href=True)[:30]
            ],
            "meta_description": meta_desc,
        }
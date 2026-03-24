"""
Flights MCP Server
Tools: flights_search_offers, flights_confirm_price,
       flights_search_airports, flights_nearest_airports
Uses Amadeus Self-Service API with OAuth2 client credentials.

Same interface as GmailMCP and WebResearchMCP:
  - get_tool_definitions() -> list of Claude tool schemas
  - execute(tool_name, params) -> dict result
"""
import time
import requests


class FlightsMCP:
    """MCP server that gives agents Amadeus flight search access."""

    BASE_URL = "https://api.amadeus.com"

    def __init__(self, client_id, client_secret):
        """
        Initialize with Amadeus API credentials.

        Args:
            client_id: From Amadeus developer portal (Self-Service)
            client_secret: From Amadeus developer portal
        """
        self.client_id = client_id
        self.client_secret = client_secret
        self._access_token = None
        self._token_expires_at = 0

    # ── Auth ────────────────────────────────────────────────────────

    def _ensure_token(self):
        """Fetch or refresh the Amadeus OAuth2 bearer token."""
        if self._access_token and time.time() < self._token_expires_at:
            return

        resp = requests.post(
            f"{self.BASE_URL}/v1/security/oauth2/token",
            data={
                "grant_type": "client_credentials",
                "client_id": self.client_id,
                "client_secret": self.client_secret,
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            timeout=15,
        )
        resp.raise_for_status()
        body = resp.json()
        self._access_token = body["access_token"]
        # Refresh 60s before actual expiry
        self._token_expires_at = time.time() + body.get("expires_in", 1799) - 60

    def _authed_get(self, path, params=None):
        """Authenticated GET to Amadeus API."""
        self._ensure_token()
        resp = requests.get(
            f"{self.BASE_URL}{path}",
            params=params,
            headers={
                "Authorization": f"Bearer {self._access_token}",
                "Accept": "application/json",
            },
            timeout=30,
        )
        resp.raise_for_status()
        return resp.json()

    def _authed_post(self, path, json_body):
        """Authenticated POST to Amadeus API."""
        self._ensure_token()
        resp = requests.post(
            f"{self.BASE_URL}{path}",
            json=json_body,
            headers={
                "Authorization": f"Bearer {self._access_token}",
                "Accept": "application/json",
            },
            timeout=30,
        )
        resp.raise_for_status()
        return resp.json()

    # ── Tool definitions (Claude reads these) ───────────────────────

    def get_tool_definitions(self):
        """
        Returns tool definitions in Claude's tool-use format.
        Claude reads these to understand what it can do with flights.
        """
        return [
            {
                "name": "flights_search_offers",
                "description": (
                    "Search for available flights between two airports. "
                    "Returns pricing, airlines, departure/arrival times, "
                    "duration, number of stops, and cabin class for each "
                    "offer. Use flights_search_airports first if the user "
                    "gives a city name instead of an IATA airport code."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "origin": {
                            "type": "string",
                            "description": (
                                "IATA code of departure airport, e.g. "
                                "'IAH', 'JFK', 'LHR'. Must be 3 letters."
                            ),
                        },
                        "destination": {
                            "type": "string",
                            "description": (
                                "IATA code of arrival airport, e.g. "
                                "'LAX', 'CDG', 'NRT'. Must be 3 letters."
                            ),
                        },
                        "departure_date": {
                            "type": "string",
                            "description": "Departure date YYYY-MM-DD",
                        },
                        "return_date": {
                            "type": "string",
                            "description": (
                                "Return date YYYY-MM-DD for round-trip. "
                                "Omit for one-way."
                            ),
                        },
                        "adults": {
                            "type": "integer",
                            "description": "Adult passengers (default: 1)",
                            "default": 1,
                        },
                        "travel_class": {
                            "type": "string",
                            "description": (
                                "ECONOMY, PREMIUM_ECONOMY, BUSINESS, "
                                "or FIRST"
                            ),
                        },
                        "nonstop": {
                            "type": "boolean",
                            "description": "Only nonstop flights",
                            "default": False,
                        },
                        "max_price": {
                            "type": "integer",
                            "description": "Max price per traveler",
                        },
                        "currency": {
                            "type": "string",
                            "description": "Currency code (default: USD)",
                            "default": "USD",
                        },
                        "max_results": {
                            "type": "integer",
                            "description": "Max offers to return (default: 5)",
                            "default": 5,
                        },
                    },
                    "required": ["origin", "destination", "departure_date"],
                },
            },
            {
                "name": "flights_confirm_price",
                "description": (
                    "Confirm the real-time price for a specific flight "
                    "offer from flights_search_offers. Search prices are "
                    "indicative - call this to get the actual bookable "
                    "price before quoting the user."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "flight_offer": {
                            "type": "object",
                            "description": (
                                "The complete flight offer object from "
                                "search results (pass the full object)."
                            ),
                        },
                    },
                    "required": ["flight_offer"],
                },
            },
            {
                "name": "flights_search_airports",
                "description": (
                    "Look up airport IATA codes by city name or partial "
                    "code. Use this before flights_search_offers when the "
                    "user says a city name like 'Houston' or 'Tokyo' "
                    "instead of an airport code."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "keyword": {
                            "type": "string",
                            "description": (
                                "City name or partial code, e.g. "
                                "'Houston', 'New York', 'LHR'"
                            ),
                        },
                        "max_results": {
                            "type": "integer",
                            "description": "Max results (default: 5)",
                            "default": 5,
                        },
                    },
                    "required": ["keyword"],
                },
            },
            {
                "name": "flights_nearest_airports",
                "description": (
                    "Find airports nearest to a GPS coordinate. Useful "
                    "when the user shares a location or city without "
                    "specifying which airport they prefer."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "latitude": {
                            "type": "number",
                            "description": "GPS latitude (-90 to 90)",
                        },
                        "longitude": {
                            "type": "number",
                            "description": "GPS longitude (-180 to 180)",
                        },
                        "radius_km": {
                            "type": "integer",
                            "description": "Search radius in km (default: 100)",
                            "default": 100,
                        },
                    },
                    "required": ["latitude", "longitude"],
                },
            },
        ]

    # ── Tool execution router ───────────────────────────────────────

    def execute(self, tool_name, params):
        """Route a tool call to the right method."""
        try:
            if tool_name == "flights_search_offers":
                return self._search_offers(params)
            elif tool_name == "flights_confirm_price":
                return self._confirm_price(params)
            elif tool_name == "flights_search_airports":
                return self._search_airports(params)
            elif tool_name == "flights_nearest_airports":
                return self._nearest_airports(params)
            else:
                return {"error": f"Unknown tool: {tool_name}"}
        except requests.exceptions.HTTPError as e:
            status = e.response.status_code if e.response else "?"
            detail = ""
            try:
                detail = e.response.json().get("detail", e.response.text[:300])
            except Exception:
                detail = str(e)
            return {"error": f"Amadeus API error ({status}): {detail}"}
        except Exception as e:
            return {"error": str(e)}

    # ── Private tool implementations ────────────────────────────────

    def _search_offers(self, params):
        """
        Search flight offers.
        Example: flights_search_offers({
            "origin": "IAH", "destination": "LAX",
            "departure_date": "2026-04-15", "adults": 1
        })

        Calls Amadeus GET /v2/shopping/flight-offers.
        Returns formatted results with airline names, times, stops, prices.
        """
        api_params = {
            "originLocationCode": params["origin"].upper(),
            "destinationLocationCode": params["destination"].upper(),
            "departureDate": params["departure_date"],
            "adults": params.get("adults", 1),
            "currencyCode": params.get("currency", "USD"),
            "max": min(params.get("max_results", 5), 50),
        }
        if params.get("return_date"):
            api_params["returnDate"] = params["return_date"]
        if params.get("travel_class"):
            api_params["travelClass"] = params["travel_class"].upper()
        if params.get("nonstop"):
            api_params["nonStop"] = "true"
        if params.get("max_price"):
            api_params["maxPrice"] = params["max_price"]

        data = self._authed_get("/v2/shopping/flight-offers", api_params)

        offers = data.get("data", [])
        carriers = data.get("dictionaries", {}).get("carriers", {})

        if not offers:
            return {
                "count": 0,
                "offers": [],
                "message": (
                    "No flights found. Try different dates, "
                    "airports, or remove filters."
                ),
            }

        # Format each offer for Claude
        formatted = []
        for i, offer in enumerate(offers):
            price = offer.get("price", {})
            itineraries = offer.get("itineraries", [])

            legs = []
            for j, itin in enumerate(itineraries):
                segments = itin.get("segments", [])
                seg_details = []
                for seg in segments:
                    carrier_code = seg.get("carrierCode", "")
                    seg_details.append({
                        "flight": f"{carrier_code}{seg.get('number', '')}",
                        "airline": carriers.get(carrier_code, carrier_code),
                        "from": seg["departure"]["iataCode"],
                        "departs": seg["departure"].get("at", "")[:16],
                        "to": seg["arrival"]["iataCode"],
                        "arrives": seg["arrival"].get("at", "")[:16],
                        "duration": self._duration_human(
                            seg.get("duration", "")
                        ),
                        "aircraft": seg.get("aircraft", {}).get("code", ""),
                    })

                legs.append({
                    "direction": "outbound" if j == 0 else "return",
                    "total_duration": self._duration_human(
                        itin.get("duration", "")
                    ),
                    "stops": len(segments) - 1,
                    "segments": seg_details,
                })

            # Get cabin class from first traveler pricing
            cabin = "unknown"
            tp = offer.get("travelerPricings", [{}])
            if tp:
                fds = tp[0].get("fareDetailsBySegment", [{}])
                if fds:
                    cabin = fds[0].get("cabin", "unknown")

            formatted.append({
                "offer_index": i + 1,
                "offer_id": offer.get("id", ""),
                "price": price.get("grandTotal", price.get("total", "?")),
                "currency": price.get("currency", "USD"),
                "cabin": cabin,
                "bookable_seats": offer.get("numberOfBookableSeats", "?"),
                "legs": legs,
                # Include raw offer for flights_confirm_price
                "_raw_offer": offer,
            })

        return {
            "count": len(formatted),
            "offers": formatted,
        }

    def _confirm_price(self, params):
        """
        Confirm real-time pricing for a flight offer.
        Example: flights_confirm_price({"flight_offer": {<raw offer>}})

        Calls Amadeus POST /v1/shopping/flight-offers/pricing.
        """
        flight_offer = params["flight_offer"]

        body = {
            "data": {
                "type": "flight-offers-pricing",
                "flightOffers": [flight_offer],
            }
        }
        data = self._authed_post(
            "/v1/shopping/flight-offers/pricing", body
        )

        confirmed = data.get("data", {}).get("flightOffers", [{}])[0]
        price = confirmed.get("price", {})

        return {
            "confirmed": True,
            "price": price.get("grandTotal", price.get("total", "?")),
            "currency": price.get("currency", "USD"),
            "price_per_traveler": price.get("grandTotal", "?"),
            "message": (
                "Price confirmed. This is valid for a limited time."
            ),
        }

    def _search_airports(self, params):
        """
        Search airports by city name or partial IATA code.
        Example: flights_search_airports({"keyword": "Houston"})

        Calls Amadeus GET /v1/reference-data/locations.
        Returns IATA codes the agent can use in flights_search_offers.
        """
        api_params = {
            "keyword": params["keyword"],
            "subType": "AIRPORT",
            "page[limit]": params.get("max_results", 5),
        }
        data = self._authed_get("/v1/reference-data/locations", api_params)

        locations = data.get("data", [])
        if not locations:
            return {
                "count": 0,
                "airports": [],
                "keyword": params["keyword"],
                "message": (
                    f"No airports found for '{params['keyword']}'. "
                    "Try a different spelling or city name."
                ),
            }

        airports = []
        for loc in locations:
            addr = loc.get("address", {})
            airports.append({
                "iata_code": loc.get("iataCode", "?"),
                "name": loc.get("name", "Unknown"),
                "city": addr.get("cityName", ""),
                "country": addr.get("countryCode", ""),
            })

        return {
            "keyword": params["keyword"],
            "count": len(airports),
            "airports": airports,
        }

    def _nearest_airports(self, params):
        """
        Find airports nearest to GPS coordinates.
        Example: flights_nearest_airports({
            "latitude": 29.7604, "longitude": -95.3698
        })

        Calls Amadeus GET /v1/reference-data/locations/airports.
        """
        api_params = {
            "latitude": params["latitude"],
            "longitude": params["longitude"],
            "radius": min(params.get("radius_km", 100), 500),
        }
        data = self._authed_get(
            "/v1/reference-data/locations/airports", api_params
        )

        locations = data.get("data", [])
        if not locations:
            return {
                "count": 0,
                "airports": [],
                "message": "No airports found within the search radius.",
            }

        airports = []
        for loc in locations:
            addr = loc.get("address", {})
            dist = loc.get("distance", {})
            airports.append({
                "iata_code": loc.get("iataCode", "?"),
                "name": loc.get("name", "Unknown"),
                "city": addr.get("cityName", ""),
                "country": addr.get("countryCode", ""),
                "distance_km": dist.get("value", "?"),
            })

        return {
            "count": len(airports),
            "airports": airports,
        }

    # ── Helpers ──────────────────────────────────────────────────────

    @staticmethod
    def _duration_human(iso_dur):
        """Convert 'PT2H35M' to '2h 35m'."""
        if not iso_dur:
            return ""
        dur = iso_dur.replace("PT", "")
        parts = []
        if "H" in dur:
            h, dur = dur.split("H")
            parts.append(f"{h}h")
        if "M" in dur:
            m = dur.replace("M", "")
            if m:
                parts.append(f"{m}m")
        return " ".join(parts) or iso_dur
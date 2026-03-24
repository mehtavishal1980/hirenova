"""
PowerPoint MCP Server
Tools: create_presentation, add_slide, add_image_slide, save_presentation

Professional dark-navy slide design (McKinsey/Deloitte corporate style):
  - Dark navy background (#0F2040) on every slide
  - White title text (36 pt centered for title slide, 28 pt left for content)
  - Light blue-white body text (#CCD6E8, 19 pt) with bullet prefixes
  - Bright-blue accent line (#00B4D8) separating title from body
  - Slide number in the bottom-right corner
  - Consistent 0.6" left/right margins

Same interface as GmailMCP and WebResearchMCP:
  - get_tool_definitions() -> list of Claude tool schemas
  - execute(tool_name, params) -> dict result

State note: Presentation objects are stored in self._presentations for the
lifetime of one agent execution (a single Lambda invocation).
"""
import io
import base64
import uuid
import datetime
import requests
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN

# ── Design tokens ──────────────────────────────────────────────────────────────
_NAVY   = RGBColor(0x0F, 0x20, 0x40)   # #0F2040 – slide background
_WHITE  = RGBColor(0xFF, 0xFF, 0xFF)   # #FFFFFF – title text
_BODY   = RGBColor(0xCC, 0xD6, 0xE8)   # #CCD6E8 – body / subtitle text
_ACCENT = RGBColor(0x00, 0xB4, 0xD8)   # #00B4D8 – accent line (bright blue)
_MUTED  = RGBColor(0x7A, 0x92, 0xAC)   # #7A92AC – slide numbers / captions

_W = Inches(10)    # slide width
_H = Inches(7.5)   # slide height
_M = Inches(0.6)   # left / right margin


class PowerPointMCP:
    """MCP server that gives agents PowerPoint presentation creation capabilities."""

    def __init__(self):
        # Keyed by presentation_id -> Presentation object.
        # Lives for the duration of one agent execution loop.
        self._presentations = {}

    # ── Tool definitions (Claude reads these) ────────────────────────

    def get_tool_definitions(self):
        """
        Returns tool definitions in Claude's tool-use format.
        Claude reads these to understand what it can do with PowerPoint.
        """
        return [
            {
                "name": "create_presentation",
                "description": (
                    "Create a new PowerPoint presentation with a title slide. "
                    "PREFER BATCH MODE: pass a 'slides' array and a 'filename' "
                    "to build and save the entire deck in one call — ideal for "
                    "multi-slide decks where all content is known upfront. "
                    "Without 'slides', returns a presentation_id for incremental "
                    "use with add_slide / add_image_slide / save_presentation."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "title": {
                            "type": "string",
                            "description": "Main title for the presentation title slide",
                        },
                        "subtitle": {
                            "type": "string",
                            "description": "Optional subtitle shown below the title (defaults to current month/year)",
                        },
                        "slides": {
                            "type": "array",
                            "description": (
                                "BATCH MODE: list of slides to add after the title slide. "
                                "Each item must have 'type' ('content' or 'image') and "
                                "'title'. Content slides need 'bullet_points' (array of "
                                "strings). Image slides need 'image_source' (URL or path) "
                                "and optional 'caption'."
                            ),
                            "items": {
                                "type": "object",
                                "properties": {
                                    "type": {
                                        "type": "string",
                                        "enum": ["content", "image"],
                                        "description": "'content' for bullet-point slide, 'image' for image slide",
                                    },
                                    "title": {"type": "string", "description": "Slide title"},
                                    "bullet_points": {
                                        "type": "array",
                                        "items": {"type": "string"},
                                        "description": "Bullet points (required for type 'content')",
                                    },
                                    "image_source": {
                                        "type": "string",
                                        "description": "Image URL or local path (required for type 'image')",
                                    },
                                    "caption": {
                                        "type": "string",
                                        "description": "Optional caption for image slides",
                                    },
                                },
                                "required": ["type", "title"],
                            },
                        },
                        "filename": {
                            "type": "string",
                            "description": (
                                "BATCH MODE: if provided alongside 'slides', saves the "
                                "deck immediately and returns the base64 .pptx content — "
                                "no separate save_presentation call needed."
                            ),
                        },
                    },
                    "required": ["title"],
                },
            },
            {
                "name": "add_slide",
                "description": (
                    "Add a content slide with a title and bullet points to an "
                    "existing presentation. Use create_presentation first to get "
                    "a presentation_id."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "presentation_id": {
                            "type": "string",
                            "description": "ID returned by create_presentation",
                        },
                        "title": {
                            "type": "string",
                            "description": "Slide title",
                        },
                        "bullet_points": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "List of bullet point strings for the slide body",
                        },
                    },
                    "required": ["presentation_id", "title", "bullet_points"],
                },
            },
            {
                "name": "add_image_slide",
                "description": (
                    "Add a slide with a title and an image to an existing "
                    "presentation. The image can be a URL (downloaded automatically) "
                    "or a local file path. Supports JPEG, PNG, GIF, BMP."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "presentation_id": {
                            "type": "string",
                            "description": "ID returned by create_presentation",
                        },
                        "title": {
                            "type": "string",
                            "description": "Slide title",
                        },
                        "image_source": {
                            "type": "string",
                            "description": (
                                "URL or local file path of the image to embed. "
                                "URLs are downloaded automatically."
                            ),
                        },
                        "caption": {
                            "type": "string",
                            "description": "Optional caption text displayed below the image",
                        },
                    },
                    "required": ["presentation_id", "title", "image_source"],
                },
            },
            {
                "name": "save_presentation",
                "description": (
                    "Save the completed presentation as a .pptx file. "
                    "Returns filename, slide_count, file_size_kb, tmp_path, and "
                    "content_base64. To email the file, pass 'tmp_path' (not "
                    "content_base64) to send_email's attachments — it is a short "
                    "string and avoids copying large base64 data through the model."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "presentation_id": {
                            "type": "string",
                            "description": "ID returned by create_presentation",
                        },
                        "filename": {
                            "type": "string",
                            "description": (
                                "Output filename without extension, e.g. 'Q3_Report'. "
                                "A .pptx extension is added automatically."
                            ),
                        },
                    },
                    "required": ["presentation_id", "filename"],
                },
            },
        ]

    # ── Tool execution router ────────────────────────────────────────

    def execute(self, tool_name, params):
        """Route a tool call to the right method."""
        try:
            if tool_name == "create_presentation":
                return self._create_presentation(params)
            elif tool_name == "add_slide":
                return self._add_slide(params)
            elif tool_name == "add_image_slide":
                return self._add_image_slide(params)
            elif tool_name == "save_presentation":
                return self._save_presentation(params)
            else:
                return {"error": f"Unknown tool: {tool_name}"}
        except Exception as e:
            return {"error": str(e)}

    # ── Private tool implementations ─────────────────────────────────

    def _create_presentation(self, params):
        """
        Create a new Presentation with a styled title slide.
        Example (incremental): create_presentation({"title": "Q3 Results"})
        Example (batch):       create_presentation({
            "title": "Q3 Results", "subtitle": "October 2025",
            "filename": "Q3_Report",
            "slides": [
                {"type": "content", "title": "Agenda", "bullet_points": ["..."]},
                {"type": "image",   "title": "Chart",  "image_source": "https://..."},
            ]
        })
        """
        prs = Presentation()
        prs.slide_width = _W
        prs.slide_height = _H

        # Title slide
        self._build_title_slide(prs, params["title"], params.get("subtitle"))

        presentation_id = f"pptx_{uuid.uuid4().hex[:8]}"
        self._presentations[presentation_id] = prs

        # ── Batch mode: process additional slides now ────────────────
        slides_input = params.get("slides") or []
        errors = []
        for i, s in enumerate(slides_input):
            try:
                if s.get("type") == "image":
                    self._build_image_slide(prs, s)
                else:
                    self._build_content_slide(prs, s)
            except Exception as e:
                errors.append(f"Slide {i + 2}: {e}")

        result = {
            "presentation_id": presentation_id,
            "title": params["title"],
            "slide_count": len(prs.slides),
        }
        if errors:
            result["warnings"] = errors

        # ── Auto-save if filename provided in batch call ─────────────
        if params.get("filename") and slides_input:
            save_result = self._save_presentation(
                {"presentation_id": presentation_id, "filename": params["filename"]}
            )
            result.update(save_result)
        else:
            result["message"] = (
                f"Presentation '{params['title']}' created with {len(prs.slides)} slide(s). "
                f"Use presentation_id '{presentation_id}' for subsequent calls."
            )

        return result

    def _add_slide(self, params):
        """Add a bullet-point content slide (incremental mode)."""
        prs = self._get_presentation(params["presentation_id"])
        self._build_content_slide(prs, params)
        return {
            "presentation_id": params["presentation_id"],
            "slide_number": len(prs.slides),
            "title": params["title"],
            "bullet_count": len(params["bullet_points"]),
        }

    def _add_image_slide(self, params):
        """Add a title + image slide (incremental mode)."""
        prs = self._get_presentation(params["presentation_id"])
        self._build_image_slide(prs, params)
        return {
            "presentation_id": params["presentation_id"],
            "slide_number": len(prs.slides),
            "title": params["title"],
            "image_source": params["image_source"],
        }

    def _save_presentation(self, params):
        """
        Serialize the presentation and return it as base64.
        Saves to /tmp/ (available in Lambda) and base64-encodes the bytes so
        the frontend can decode and offer a file download to the user.
        """
        prs = self._get_presentation(params["presentation_id"])

        safe_name = params["filename"].replace("/", "_").replace("\\", "_")
        if not safe_name.endswith(".pptx"):
            safe_name += ".pptx"

        tmp_path = f"/tmp/{safe_name}"
        prs.save(tmp_path)

        with open(tmp_path, "rb") as f:
            file_bytes = f.read()

        return {
            "saved": True,
            "filename": safe_name,
            "tmp_path": tmp_path,
            "slide_count": len(prs.slides),
            "file_size_kb": round(len(file_bytes) / 1024, 1),
            "content_base64": base64.b64encode(file_bytes).decode("utf-8"),
        }

    # ── Slide builders ───────────────────────────────────────────────

    def _build_title_slide(self, prs, title, subtitle=None):
        """
        Title slide: dark navy background, large centered title, accent line,
        and a date/subtitle line beneath it. No slide number on the cover.
        """
        slide = prs.slides.add_slide(self._blank_layout(prs))
        self._apply_background(slide)

        date_str = subtitle or datetime.date.today().strftime("%B %Y")
        content_w = _W - 2 * _M

        # Main title — centered, 36 pt, bold, white
        txb = slide.shapes.add_textbox(_M, Inches(2.5), content_w, Inches(1.8))
        tf = txb.text_frame
        tf.word_wrap = True
        p = tf.paragraphs[0]
        p.alignment = PP_ALIGN.CENTER
        run = p.add_run()
        run.text = title
        run.font.size = Pt(36)
        run.font.bold = True
        run.font.color.rgb = _WHITE

        # Accent line — centered, 4.5" wide
        line_w = Inches(4.5)
        self._add_accent_line(slide, (_W - line_w) / 2, Inches(4.42), line_w)

        # Subtitle / date — centered, 18 pt, body color
        txb2 = slide.shapes.add_textbox(_M, Inches(4.6), content_w, Inches(0.55))
        tf2 = txb2.text_frame
        tf2.word_wrap = False
        p2 = tf2.paragraphs[0]
        p2.alignment = PP_ALIGN.CENTER
        run2 = p2.add_run()
        run2.text = date_str
        run2.font.size = Pt(18)
        run2.font.bold = False
        run2.font.color.rgb = _BODY

    def _build_content_slide(self, prs, slide_data):
        """
        Bullet-point content slide:
          - Title (28 pt bold white) at top with a 0.6" left margin
          - Bright-blue accent line below the title
          - Body text (19 pt, _BODY color) with "• " bullet prefixes
          - Sub-bullets (lines with leading whitespace) at 16 pt with "  –" prefix
          - Slide number in bottom-right corner
        """
        slide = prs.slides.add_slide(self._blank_layout(prs))
        slide_num = len(prs.slides)
        self._apply_background(slide)

        content_w = _W - 2 * _M

        # Title — 28 pt bold white, left-aligned
        txb = slide.shapes.add_textbox(_M, Inches(0.38), content_w, Inches(1.0))
        tf = txb.text_frame
        tf.word_wrap = True
        p = tf.paragraphs[0]
        p.alignment = PP_ALIGN.LEFT
        run = p.add_run()
        run.text = slide_data["title"]
        run.font.size = Pt(28)
        run.font.bold = True
        run.font.color.rgb = _WHITE

        # Accent line below title
        self._add_accent_line(slide, _M, Inches(1.45), content_w)

        # Body / bullets
        body_top = Inches(1.65)
        body_h = _H - body_top - Inches(0.55)  # leave room for slide number
        txb2 = slide.shapes.add_textbox(_M, body_top, content_w, body_h)
        tf2 = txb2.text_frame
        tf2.word_wrap = True

        bullet_points = slide_data.get("bullet_points") or []
        for i, raw in enumerate(bullet_points):
            para = tf2.paragraphs[0] if i == 0 else tf2.add_paragraph()
            text = str(raw)
            stripped = text.lstrip()
            is_sub = text != stripped and stripped  # has leading whitespace -> sub-bullet

            # Strip any existing bullet prefixes to re-apply consistently
            clean = stripped.lstrip("-–•* \t")
            prefix = "    \u2013 " if is_sub else "\u2022 "  # "  – " or "• "

            run = para.add_run()
            run.text = prefix + clean
            run.font.size = Pt(16) if is_sub else Pt(19)
            run.font.color.rgb = _BODY
            run.font.bold = False
            para.space_before = Pt(3 if is_sub else 8)
            para.space_after = Pt(1)
            para.line_spacing = Pt(20) if is_sub else Pt(24)

        self._add_slide_number(slide, slide_num)

    def _build_image_slide(self, prs, slide_data):
        """
        Image slide: same header as content slides (title + accent line),
        image centered in the content area, optional caption at the bottom.
        """
        slide = prs.slides.add_slide(self._blank_layout(prs))
        slide_num = len(prs.slides)
        self._apply_background(slide)

        content_w = _W - 2 * _M

        # Title
        txb = slide.shapes.add_textbox(_M, Inches(0.38), content_w, Inches(1.0))
        tf = txb.text_frame
        tf.word_wrap = True
        p = tf.paragraphs[0]
        p.alignment = PP_ALIGN.LEFT
        run = p.add_run()
        run.text = slide_data["title"]
        run.font.size = Pt(28)
        run.font.bold = True
        run.font.color.rgb = _WHITE

        # Accent line
        self._add_accent_line(slide, _M, Inches(1.45), content_w)

        # Fetch image
        image_source = slide_data["image_source"]
        if image_source.startswith("http://") or image_source.startswith("https://"):
            resp = requests.get(image_source, timeout=15)
            resp.raise_for_status()
            image_stream = io.BytesIO(resp.content)
        else:
            with open(image_source, "rb") as f:
                image_stream = io.BytesIO(f.read())

        caption = slide_data.get("caption")
        img_top = Inches(1.65)
        img_h = Inches(4.6) if not caption else Inches(4.15)

        slide.shapes.add_picture(image_stream, _M, img_top, content_w, img_h)

        # Caption
        if caption:
            cap_top = img_top + img_h + Inches(0.08)
            txb2 = slide.shapes.add_textbox(_M, cap_top, content_w, Inches(0.38))
            tf2 = txb2.text_frame
            tf2.word_wrap = True
            p2 = tf2.paragraphs[0]
            p2.alignment = PP_ALIGN.CENTER
            run2 = p2.add_run()
            run2.text = caption
            run2.font.size = Pt(12)
            run2.font.color.rgb = _MUTED
            run2.font.bold = False

        self._add_slide_number(slide, slide_num)

    # ── Design helpers ───────────────────────────────────────────────

    def _blank_layout(self, prs):
        """Return the first slide layout that has no placeholders (blank)."""
        for layout in prs.slide_layouts:
            if not layout.placeholders:
                return layout
        return prs.slide_layouts[6]  # fallback

    def _apply_background(self, slide):
        """Set the slide background to dark navy using python-pptx's background API."""
        fill = slide.background.fill
        fill.solid()
        fill.fore_color.rgb = _NAVY

    def _add_accent_line(self, slide, left, top, width):
        """
        Add a thin bright-blue horizontal accent bar below the title.
        Implemented as a filled, border-less textbox (4 pt tall).
        """
        bar = slide.shapes.add_textbox(left, top, width, Pt(4))
        bar.fill.solid()
        bar.fill.fore_color.rgb = _ACCENT
        bar.line.fill.background()  # no visible border

    def _add_slide_number(self, slide, number):
        """Place the slide number in the bottom-right corner (9 pt, muted)."""
        txb = slide.shapes.add_textbox(
            _W - Inches(0.92), _H - Inches(0.40),
            Inches(0.75), Inches(0.30),
        )
        tf = txb.text_frame
        tf.word_wrap = False
        p = tf.paragraphs[0]
        p.alignment = PP_ALIGN.RIGHT
        run = p.add_run()
        run.text = str(number)
        run.font.size = Pt(9)
        run.font.color.rgb = _MUTED
        run.font.bold = False

    def _get_presentation(self, presentation_id):
        """Look up a live Presentation object by ID."""
        prs = self._presentations.get(presentation_id)
        if prs is None:
            raise ValueError(
                f"Presentation '{presentation_id}' not found. "
                "Call create_presentation first to get a valid presentation_id."
            )
        return prs

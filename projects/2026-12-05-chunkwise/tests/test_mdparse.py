from chunkwise.mdparse import heading_path_at, parse

DOC = """# Guide

Intro paragraph
spanning two lines.

## Cache

### Configuration

| Parameter | Default |
|---|---|
| `a` | 1 |
| `b` | 2 |

1. First step.
2. Second step
   continued here.

```
cmd --flag
# not a heading inside code
```
"""


def test_units_and_offsets():
    units = parse(DOC)
    kinds = [u.kind for u in units]
    assert kinds == [
        "heading", "paragraph", "heading", "heading",
        "table_header", "table_row", "table_row",
        "list_item", "list_item", "code",
    ]
    para = units[1]
    assert para.text(DOC) == "Intro paragraph\nspanning two lines."
    assert units[5].text(DOC) == "| `a` | 1 |"
    assert units[8].text(DOC) == "2. Second step\n   continued here."
    assert units[9].text(DOC).startswith("```") and units[9].text(DOC).endswith("```")


def test_heading_paths_and_code_does_not_open_headings():
    units = parse(DOC)
    assert units[1].path == ("Guide",)
    assert units[5].path == ("Guide", "Cache", "Configuration")
    assert units[9].path == ("Guide", "Cache", "Configuration")
    assert units[4].table_id == units[5].table_id == units[6].table_id


def test_sibling_heading_pops_path():
    doc = "# A\n\n## B\n\n### C\n\ntext\n\n## D\n\nmore\n"
    units = parse(doc)
    assert units[-1].path == ("A", "D")
    assert heading_path_at(units, doc.index("text")) == ("A", "B", "C")
    assert heading_path_at(units, 0) == ("A",)

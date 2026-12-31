from scripts.verify_repo import _markdown_link_targets


def test_link_checker_ignores_inline_code_and_fenced_examples():
    text = """See `missing.py` as an example.
```python
[not a link](missing.py)
```
[real link](docs/real.md)
[reference]: ./README.md
"""
    assert _markdown_link_targets(text) == [(5, "docs/real.md"), (6, "./README.md")]

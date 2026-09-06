from draft_ai.yahoo.yjson import collection_count, first, iter_collection, merge_parts


def test_merge_parts_flattens_nested_lists():
    parts = [[{"a": 1}, {"b": 2}], {"c": 3}, "ignored"]
    assert merge_parts(parts) == {"a": 1, "b": 2, "c": 3}


def test_iter_collection_skips_count_and_merges():
    node = {"0": {"league": [{"league_key": "x"}, {"settings": [{"draft_type": "live"}]}]}, "count": 1}
    items = list(iter_collection(node, "league"))
    assert items == [{"league_key": "x", "settings": [{"draft_type": "live"}]}]
    assert collection_count(node) == 1


def test_first_searches_depth_first():
    payload = {"fantasy_content": {"users": {"0": {"user": [{"guid": "g"}]}}}}
    assert first(payload, "guid") == "g"
    assert first(payload, "nope") is None

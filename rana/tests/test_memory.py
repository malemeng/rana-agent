from __future__ import annotations

from rana.memory import MemoryStore, memory_block


def make_store(tmp_path) -> MemoryStore:
    return MemoryStore(tmp_path / "mem.sqlite")


def test_add_and_count(tmp_path):
    store = make_store(tmp_path)
    assert store.add("用户对花生过敏") == 1
    assert store.add("用户住在杭州西湖区") == 2
    assert store.count() == 2
    store.close()


def test_blank_content_rejected(tmp_path):
    store = make_store(tmp_path)
    try:
        store.add("   ")
    except ValueError:
        pass
    else:
        raise AssertionError("空内容应当被拒绝")
    store.close()


def test_recall_by_chinese_substring(tmp_path):
    store = make_store(tmp_path)
    store.add("用户对花生过敏，外出就餐要避开花生制品")
    store.add("用户住在杭州西湖区")
    assert "花生" in store.recall("花生")[0]
    assert "西湖区" in store.recall("西湖区")[0]
    store.close()


def test_recall_splits_multi_question(tmp_path):
    """一整句里有两个问题时，两段都要能召回。"""
    store = make_store(tmp_path)
    store.add("我对花生过敏")
    store.add("我住在杭州西湖区")
    hits = store.recall("我住哪儿？我有什么饮食禁忌？")
    assert len(hits) == 2, hits
    store.close()


def test_recall_empty_query(tmp_path):
    store = make_store(tmp_path)
    store.add("我对花生过敏")
    assert store.recall("") == []
    store.close()


def test_memory_block_format(tmp_path):
    assert memory_block([]) == ""
    block = memory_block(["我对花生过敏"])
    assert "花生" in block
    assert block.startswith("\n\n你已经知道的长期记忆")

"""语义定位与 uiautomator 树解析：一屏上"有几个同名控件"由这里定。"""
from __future__ import annotations

from pointcheck.ui import Frame, Node, ground, parse_uiautomator, parse_windows, pick


def node(text="", *, desc="", rid="", clickable=True, enabled=True, checked=False, checkable=False,
         bounds=(0, 0, 200, 100)) -> Node:
    return Node(text=text, content_desc=desc, resource_id=rid, clickable=clickable, checkable=checkable,
                enabled=enabled, checked=checked, bounds=bounds)


def frame(nodes, label="f", activity="") -> Frame:
    return Frame(label=label, activity=activity, nodes=list(nodes), screenshot=f"{label}.png")


def test_two_candidates_are_not_clicked():
    hits = ground(frame([node("编辑", bounds=(0, 0, 200, 100)), node("编辑", bounds=(0, 400, 200, 500))]), "编辑")
    assert len(hits) == 2
    assert pick(hits) is None, "多候选必须返回 None，让上层报出去而不是点第一个"


def test_disabled_duplicate_still_ambiguous():
    hits = ground(frame([node("编辑"), node("编辑", enabled=False)]), "编辑")
    assert pick(hits) is not None, "只有一个可用时允许定位"


def test_only_clickable_matched_for_tap():
    assert ground(frame([node("设置", clickable=False)]), "设置") == []


def test_text_on_child_resolves_to_smallest_clickable_row():
    # 真机常见形态：行是 FrameLayout（可点），文字在它里面的 TextView（不可点）
    rows = [node(rid="com.x:id/row_a", clickable=True, bounds=(0, 200, 1080, 360)),
            node("通知", clickable=False, bounds=(40, 240, 400, 320)),
            node(rid="com.x:id/row_b", clickable=True, bounds=(0, 360, 1080, 520)),
            node("通知", clickable=False, bounds=(40, 400, 400, 480))]
    hits = ground(frame(rows), "通知")
    assert len(hits) == 2, "同名文字出现在两个行上仍然是歧义，不能点第一个"
    assert [item.node.resource_id for item in hits] == ["com.x:id/row_a", "com.x:id/row_b"], "候选要落在能点的那个容器上"


def test_same_text_twice_in_one_row_counts_once():
    rows = [node(rid="com.x:id/row", clickable=True, bounds=(0, 200, 1080, 360)),
            node("通知", clickable=False, bounds=(40, 240, 300, 300)),
            node("通知 未读", clickable=False, bounds=(40, 300, 300, 350))]
    assert len(ground(frame(rows), "通知")) == 1


def test_nested_clickables_pick_the_inner():
    rows = [node(rid="com.x:id/card", clickable=True, bounds=(0, 0, 1080, 800)),
            node(rid="com.x:id/btn", clickable=True, bounds=(80, 300, 400, 420)),
            node("保存", clickable=False, bounds=(150, 330, 330, 390))]
    hits = ground(frame(rows), "保存")
    assert len(hits) == 1
    assert hits[0].node.resource_id == "com.x:id/btn", "取最小的可点容器，别整卡点下去"


def test_resource_id_and_desc_prefixes():
    screen = frame([node(rid="com.x:id/btn_ok"), node(desc="返回上一级")])
    assert len(ground(screen, "id/btn_ok")) == 1
    assert len(ground(screen, "desc/返回")) == 1


def test_real_uiautomator_xml_parses():
    xml = ('<hierarchy rotation="0"><node index="0" text="我的" resource-id="com.x:id/tab" '
           'class="android.widget.TextView" package="com.x" content-desc="" checkable="false" '
           'checked="false" enabled="true" focusable="false" focused="false" scrollable="false" '
           'clickable="true" long-clickable="false" password="false" selected="false" '
           'bounds="[720,2040][1080,2160]" /></hierarchy>')
    nodes = parse_uiautomator(xml)
    assert nodes[0].text == "我的"
    assert nodes[0].bounds == (720, 2040, 1080, 2160)
    assert nodes[0].clickable
    assert nodes[0].center() == (900, 2100)


def test_dump_groups_nodes_by_window():
    xml = ('<displays><display><window bounds="[0,0][500,1000]"><hierarchy>'
           '<node text="栏" package="com.a" bounds="[0,0][10,10]"/>'
           '</hierarchy></window><window bounds="[500,0][1000,1000]"><hierarchy>'
           '<node text="内容" package="com.b" bounds="[500,0][520,20]"/>'
           '</hierarchy></window></display></displays>')
    groups = parse_windows(xml)
    assert [g.package for g in groups] == ["com.a", "com.b"]
    assert [[n.text for n in g.nodes] for g in groups] == [["栏"], ["内容"]]


def test_single_window_dump_is_one_window():
    groups = parse_windows('<hierarchy><node text="x" package="com.a"/></hierarchy>')
    assert len(groups) == 1
    assert groups[0].nodes[0].text == "x"

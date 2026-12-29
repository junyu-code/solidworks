"""SolidWorks 文档打开兼容路径测试。"""
from pathlib import Path

from scripts import sw_connect


class FakeModel:
    """@brief 最小文档对象。"""


def test_close_work_window_keeps_unsaved_and_user_parts(tmp_path):
    """窗口清理只处理本轮打开、已核对且没有待保存修改的临时零件。"""
    from types import SimpleNamespace

    path = tmp_path / "密封圈.sldprt"
    path.touch()
    model = SimpleNamespace(GetPathName=str(path), GetTitle=path.name, Visible=True,
                            SketchManager=SimpleNamespace(ActiveSketch=None), GetSaveFlag=True)
    closed = []

    def close(title):
        closed.append(title)
        model.Visible = False

    sw = SimpleNamespace(GetDocuments=[model], CloseDoc=close, GetOpenDocumentByName=lambda _: model)
    assert not sw_connect.close_work_window(sw, model, set(), verified=True)
    model.GetSaveFlag = False
    assert not sw_connect.close_work_window(sw, model, {path.name.upper()}, verified=True)
    assert not sw_connect.close_work_window(sw, model, set())
    model.SketchManager.ActiveSketch = object()
    assert not sw_connect.close_work_window(sw, model, set(), verified=True)
    model.SketchManager.ActiveSketch = None
    sw.GetDocuments.append(model)
    assert not sw_connect.close_work_window(sw, model, set(), verified=True)
    sw.GetDocuments.pop()
    assert sw_connect.close_work_window(sw, model, set(), verified=True)
    assert closed == [path.name]


def test_close_work_window_checks_assembly_edit_target(tmp_path):
    """总装根组件可收起，在位编辑子件时保留总装。"""
    from types import SimpleNamespace

    path = tmp_path / "总装.SLDASM"
    path.touch()
    model = SimpleNamespace(
        GetPathName=str(path), GetTitle=path.name, Visible=True, GetSaveFlag=False,
        SketchManager=SimpleNamespace(ActiveSketch=None), GetEditTargetComponent=object(),
        GetEditTarget=SimpleNamespace(GetPathName=str(tmp_path / "子件.SLDPRT")),
    )
    closed = []
    sw = SimpleNamespace(GetDocuments=[model], CloseDoc=closed.append, GetOpenDocumentByName=lambda _: None)
    assert not sw_connect.close_work_window(sw, model, set(), verified=True)
    assert not closed
    model.GetEditTarget = model
    assert sw_connect.close_work_window(sw, model, set(), verified=True)
    assert closed == [path.name]


def test_open_document_reuses_existing_model(tmp_path):
    """@brief 装配体已加载组件时不重复调用 OpenDoc6。"""
    source = tmp_path / "part.sldprt"
    source.write_bytes(b"part")
    expected = FakeModel()

    class FakeSolidWorks:
        def GetOpenDocumentByName(self, path):
            assert Path(path) == source.resolve()
            return expected

        def OpenDoc6(self, *_args):
            raise AssertionError("不应重复打开已加载文档")

    assert sw_connect.open_document(FakeSolidWorks(), source) is expected


def test_open_document_falls_back_to_dynamic_proxy(tmp_path, monkeypatch):
    """@brief makepy 拒绝 by-ref VARIANT 时使用动态代理。"""
    source = tmp_path / "part.sldprt"
    source.write_bytes(b"part")
    expected = FakeModel()

    class GeneratedSolidWorks:
        _oleobj_ = object()

        def GetOpenDocumentByName(self, _path):
            return None

        def OpenDoc6(self, *_args):
            raise TypeError("int() argument must not be VARIANT")

    class DynamicSolidWorks:
        def OpenDoc6(self, _path, _doc_type, _options, _configuration, errors, warnings):
            errors.value = 0
            warnings.value = 0
            return expected

    monkeypatch.setattr(
        sw_connect.win32com_client.dynamic,
        "DumbDispatch",
        lambda ole_object, _name: DynamicSolidWorks() if ole_object is GeneratedSolidWorks._oleobj_ else None,
    )

    assert sw_connect.open_document(GeneratedSolidWorks(), source, silent=True) is expected


def test_step_import_falls_back_to_dynamic_loadfile4(tmp_path, monkeypatch):
    """@brief SW2026 LoadFile4 的 by-ref VARIANT 失败时也必须切换动态代理。"""
    source = tmp_path / "complex.step"
    source.write_bytes(b"ISO-10303-21")
    expected = FakeModel()
    import_data = object()

    class GeneratedSolidWorks:
        _oleobj_ = object()

        def GetOpenDocumentByName(self, _path):
            return None

        def GetImportFileData(self, _path):
            return import_data

        def LoadFile4(self, *_args):
            raise TypeError("int() argument must not be VARIANT")

    class DynamicSolidWorks:
        def LoadFile4(self, path, argument, data, errors):
            assert Path(path) == source.resolve()
            assert argument == "r"
            assert data is import_data
            errors.value = 0
            return expected

    monkeypatch.setattr(sw_connect, "ensure_default_templates", lambda _sw: True)
    monkeypatch.setattr(
        sw_connect.win32com_client.dynamic,
        "DumbDispatch",
        lambda ole_object, _name: DynamicSolidWorks()
        if ole_object is GeneratedSolidWorks._oleobj_
        else None,
    )

    assert sw_connect.open_document(GeneratedSolidWorks(), source) is expected

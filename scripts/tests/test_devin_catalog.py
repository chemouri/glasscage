import importlib.util
import pathlib
import tempfile
import subprocess
import unittest
ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('catalog', ROOT / 'scripts/omniroute-devin-catalog.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class DevinCatalogTests(unittest.TestCase):
    def test_named_export(self):
        source = '"DEVIN_MODEL_CATALOG",0,[{id:"old",name:"Model [small]"}],extra'
        start,end=module.find_span(source)
        self.assertEqual(source[start:end], '[{id:"old",name:"Model [small]"}]')

    def test_webpack_export(self):
        source = '492942:(a,b,c)=>{c.d(b,{h:()=>j});let d=[["high","High"]];let j=[f("swe-1-7","SWE"),f("claude-fable-5-1","Claude")]}},123:(a,b,c)=>{}'
        start,end=module.find_span(source)
        self.assertTrue(source[start:end].startswith('[f('))
        self.assertIn('swe-1-7',source[start:end])

    def test_unknown_shape_not_patched(self):
        self.assertIsNone(module.find_span('let x=[1,2,3]'))

    def test_apply_is_idempotent_json_only(self):
        import json
        with tempfile.TemporaryDirectory() as tmp:
            path=pathlib.Path(tmp)/'chunk.js'
            path.write_text('"DEVIN_MODEL_CATALOG",0,[{id:"old"}],tail')
            (pathlib.Path(tmp)/'directory.js').mkdir()
            body=json.dumps([{'id':f'model-{i}','name':'[safe]'} for i in range(60)])
            for _ in range(2):
                subprocess.run(['python3',str(ROOT/'scripts/omniroute-devin-catalog.py'),tmp,'apply'],input=body,text=True,check=True,capture_output=True)
            self.assertEqual(path.read_text().count(module.MARKER),1)
            start,end=module.find_span(path.read_text())
            self.assertEqual(len(json.loads(path.read_text()[start:end])),60)

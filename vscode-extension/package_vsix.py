"""Dependency-free VSIX archive builder for the unsigned development package.
For a public release, use Microsoft's @vscode/vsce and the Marketplace signing workflow.
"""
import json, zipfile, argparse, xml.etree.ElementTree as ET
from pathlib import Path
ROOT=Path(__file__).resolve().parent

def build(dest):
    pkg=json.loads((ROOT/'package.json').read_text());ns='http://schemas.microsoft.com/developer/vsx-schema/2011';ET.register_namespace('',ns)
    def tag(s):return '{'+ns+'}'+s
    root=ET.Element(tag('PackageManifest'),{'Version':'2.0.0'});md=ET.SubElement(root,tag('Metadata'))
    ET.SubElement(md,tag('Identity'),{'Id':pkg['name'],'Version':pkg['version'],'Language':'en-US','Publisher':pkg['publisher']})
    ET.SubElement(md,tag('DisplayName')).text=pkg['displayName'];ET.SubElement(md,tag('Description'),{'xml:space':'preserve'}).text=pkg['description']
    ET.SubElement(md,tag('Categories')).text='Other';props=ET.SubElement(md,tag('Properties'));ET.SubElement(props,tag('Property'),{'Id':'Microsoft.VisualStudio.Code.Engine','Value':pkg['engines']['vscode']});ET.SubElement(props,tag('Property'),{'Id':'Microsoft.VisualStudio.Code.ExtensionKind','Value':'ui'})
    install=ET.SubElement(root,tag('Installation'));ET.SubElement(install,tag('InstallationTarget'),{'Id':'Microsoft.VisualStudio.Code'});ET.SubElement(root,tag('Dependencies'));assets=ET.SubElement(root,tag('Assets'))
    ET.SubElement(assets,tag('Asset'),{'Type':'Microsoft.VisualStudio.Code.Manifest','Path':'extension/package.json','Addressable':'true'})
    ET.SubElement(assets,tag('Asset'),{'Type':'Microsoft.VisualStudio.Services.Content.Details','Path':'extension/README.md','Addressable':'true'})
    manifest=ET.tostring(root,encoding='utf-8',xml_declaration=True)
    ctypes='''<?xml version="1.0" encoding="utf-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="json" ContentType="application/json"/><Default Extension="js" ContentType="application/javascript"/><Default Extension="py" ContentType="text/plain"/><Default Extension="md" ContentType="text/markdown"/><Default Extension="txt" ContentType="text/plain"/><Default Extension="vsixmanifest" ContentType="text/xml"/></Types>'''
    files=[ROOT/x for x in ('package.json','extension.js','README.md','NOTICE.md','TRACE_ROOST_LICENSE.txt')]+sorted((ROOT/'runtime').rglob('*.py'))
    dest=Path(dest);dest.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(dest,'w',compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml',ctypes);z.writestr('extension.vsixmanifest',manifest)
        for f in files:z.write(f,'extension/'+f.relative_to(ROOT).as_posix())
    with zipfile.ZipFile(dest) as z:
        assert z.testzip() is None;assert json.loads(z.read('extension/package.json'))==pkg;ET.fromstring(z.read('extension.vsixmanifest'));ET.fromstring(z.read('[Content_Types].xml'))
        assert 'extension/runtime/extension_bridge.py' in z.namelist() and 'extension/runtime/telemetry_relay.py' in z.namelist()
        print(f'{dest}: {len(z.namelist())} verified entries')
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('output');build(p.parse_args().output)

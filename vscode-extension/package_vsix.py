# ==============================================================================
# File: vscode-extension/package_vsix.py
# Purpose in project:
#   Builds the unsigned .vsix VS Code extension archive for local distribution
#   and development testing without needing external npm/vsce build tools.
# Responsibilities:
#   1. Read extension metadata from vscode-extension/package.json.
#   2. Generate the required VSIX XML manifests (extension.vsixmanifest and [Content_Types].xml).
#   3. Zip the extension entry point, docs, licenses, and Python runtime helpers into a .vsix archive.
#   4. Re-open the generated .vsix file to verify archive integrity and required runtime files.
# ==============================================================================
"""Dependency-free VSIX archive builder for the unsigned development package.
For a public release, use Microsoft's @vscode/vsce and the Marketplace signing workflow.
"""
# Import standard-library modules for JSON parsing, ZIP packaging, CLI argument parsing, and XML manifest generation.
import json, zipfile, argparse, xml.etree.ElementTree as ET
# Import Path for OS-independent filesystem path manipulation.
from pathlib import Path
# Resolve the vscode-extension/ directory containing this script so source files are located reliably regardless of CWD.
ROOT=Path(__file__).resolve().parent

# Function that constructs, writes, and verifies the .vsix archive at the given output path.
def build(dest):
    # Load the extension manifest metadata (name, version, publisher, displayName, description, engines) from package.json.
    pkg=json.loads((ROOT/'package.json').read_text())
    # Define the official Microsoft VSIX 2011 XML namespace required by VS Code's extension installer.
    ns='http://schemas.microsoft.com/developer/vsx-schema/2011'
    # Register the VSIX namespace as the default XML namespace so generated tags do not have unwanted ns0 prefixes.
    ET.register_namespace('',ns)
    # Helper function that qualifies an XML element tag name with the registered VSIX namespace.
    def tag(s):
        # Return the Clark-notation XML tag string '{namespace}tag'.
        return '{'+ns+'}'+s
    # Create the root <PackageManifest Version="2.0.0"> XML element.
    root=ET.Element(tag('PackageManifest'),{'Version':'2.0.0'})
    # Create the <Metadata> section holding identity, display strings, and properties.
    md=ET.SubElement(root,tag('Metadata'))
    # Add the <Identity> element identifying the extension ID, version, language, and publisher.
    ET.SubElement(md,tag('Identity'),{'Id':pkg['name'],'Version':pkg['version'],'Language':'en-US','Publisher':pkg['publisher']})
    # Set the human-readable <DisplayName> shown in the VS Code Extensions view.
    ET.SubElement(md,tag('DisplayName')).text=pkg['displayName']
    # Set the <Description> text while preserving whitespace formatting.
    ET.SubElement(md,tag('Description'),{'xml:space':'preserve'}).text=pkg['description']
    # Categorize the extension under "Other" in VS Code's extension metadata.
    ET.SubElement(md,tag('Categories')).text='Other'
    # Create the <Properties> container for VS Code compatibility and extension kind flags.
    props=ET.SubElement(md,tag('Properties'))
    # Declare the minimum compatible VS Code version from package.json's engines.vscode field.
    ET.SubElement(props,tag('Property'),{'Id':'Microsoft.VisualStudio.Code.Engine','Value':pkg['engines']['vscode']})
    # Declare this extension as a UI-host extension so it runs locally where Windows VS Code UI is available.
    ET.SubElement(props,tag('Property'),{'Id':'Microsoft.VisualStudio.Code.ExtensionKind','Value':'ui'})
    # Create the <Installation> section specifying which host products can install this VSIX.
    install=ET.SubElement(root,tag('Installation'))
    # Target standard desktop Visual Studio Code.
    ET.SubElement(install,tag('InstallationTarget'),{'Id':'Microsoft.VisualStudio.Code'})
    # Include an empty <Dependencies> element as required by the VSIX 2.0.0 schema.
    ET.SubElement(root,tag('Dependencies'))
    # Create the <Assets> section listing packaged manifest and README assets.
    assets=ET.SubElement(root,tag('Assets'))
    # Register package.json as the extension manifest asset inside the extension/ archive folder.
    ET.SubElement(assets,tag('Asset'),{'Type':'Microsoft.VisualStudio.Code.Manifest','Path':'extension/package.json','Addressable':'true'})
    # Register README.md as the extension details page shown in VS Code.
    ET.SubElement(assets,tag('Asset'),{'Type':'Microsoft.VisualStudio.Services.Content.Details','Path':'extension/README.md','Addressable':'true'})
    # Serialize the constructed VSIX XML manifest tree into UTF-8 bytes with an XML declaration header.
    manifest=ET.tostring(root,encoding='utf-8',xml_declaration=True)
    # Define the OPC [Content_Types].xml mapping file extensions inside the VSIX ZIP to MIME content types.
    ctypes='''<?xml version="1.0" encoding="utf-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="json" ContentType="application/json"/><Default Extension="js" ContentType="application/javascript"/><Default Extension="py" ContentType="text/plain"/><Default Extension="md" ContentType="text/markdown"/><Default Extension="txt" ContentType="text/plain"/><Default Extension="vsixmanifest" ContentType="text/xml"/></Types>'''
    # Collect the top-level extension files plus all Python runtime scripts under runtime/ in deterministic sorted order.
    files=[ROOT/x for x in ('package.json','extension.js','README.md','NOTICE.md','TRACE_ROOST_LICENSE.txt')]+sorted((ROOT/'runtime').rglob('*.py'))
    # Convert the destination output path into a Path object.
    dest=Path(dest)
    # Ensure the parent output directory exists before creating the archive.
    dest.parent.mkdir(parents=True,exist_ok=True)
    # Open the destination .vsix file as a DEFLATE-compressed ZIP archive.
    with zipfile.ZipFile(dest,'w',compression=zipfile.ZIP_DEFLATED) as z:
        # Write the OPC content types descriptor at the archive root.
        z.writestr('[Content_Types].xml',ctypes)
        # Write the VSIX manifest at the archive root.
        z.writestr('extension.vsixmanifest',manifest)
        # Add each extension file under the standard 'extension/' directory prefix with POSIX forward slashes.
        for f in files:
            # Store the file using its path relative to vscode-extension/.
            z.write(f,'extension/'+f.relative_to(ROOT).as_posix())
    # Re-open the generated .vsix archive in read mode to run post-build integrity checks.
    with zipfile.ZipFile(dest) as z:
        # Verify CRC checksums of every compressed entry in the archive (testzip returns None when all entries pass).
        assert z.testzip() is None
        # Verify that the archived package.json round-trips identically to the source manifest.
        assert json.loads(z.read('extension/package.json'))==pkg
        # Verify that the archived extension.vsixmanifest parses as valid XML.
        ET.fromstring(z.read('extension.vsixmanifest'))
        # Verify that the archived [Content_Types].xml parses as valid XML.
        ET.fromstring(z.read('[Content_Types].xml'))
        # Verify that both critical Python runtime scripts (extension_bridge.py and telemetry_relay.py) are present in the archive.
        assert 'extension/runtime/extension_bridge.py' in z.namelist() and 'extension/runtime/telemetry_relay.py' in z.namelist()
        # Print a confirmation summary showing the output path and total verified entry count.
        print(f'{dest}: {len(z.namelist())} verified entries')
# Run the CLI entry point when this script is executed directly.
if __name__=='__main__':
    # Create an argument parser for the output .vsix file path.
    p=argparse.ArgumentParser()
    # Require a single positional argument specifying where to write the built .vsix archive.
    p.add_argument('output')
    # Parse CLI arguments and invoke build() with the target output path.
    build(p.parse_args().output)

"""Synthetic parser/APK metadata tests; no Waydroid, APK, ADB or device."""
import contextlib
import importlib.util
import io
from pathlib import Path
import subprocess
import sys
import types
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
def module(name,file):
    spec=importlib.util.spec_from_file_location(name, ROOT/file)
    result=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result
codec=module("codec", "configure-codecs.py")
apk=module("apk", "install-kindle-apk.py")
with patch.dict(sys.modules,{"gbinder":types.ModuleType("gbinder")}):
    reader=module("reader", "reader_android.py")

class OfflineHelpers(unittest.TestCase):
    def test_codec_only_removes_omx(self):
        source=b'<manifest>\n  <hal><name>android.hardware.media.omx</name></hal>\n  <hal><name>keep.me</name></hal>\n</manifest>\n'
        expect=b'<manifest>\n  <hal><name>keep.me</name></hal>\n</manifest>\n'
        self.assertEqual(codec.without_omx(source),expect)
        self.assertEqual(codec.without_omx(expect),expect)
    def test_ambiguous_codec_manifest_rejected(self):
        source=b'<manifest>\n  <hal><name>android.hardware.media.omx</name></hal>\n  <hal><name>android.hardware.media.omx</name></hal>\n</manifest>'
        with self.assertRaises(ValueError):codec.without_omx(source)
        with self.assertRaises(ValueError):codec.without_omx(b'<notmanifest/>')
    def test_reader_focus_and_missing(self):
        with patch.object(reader,"service_dump",return_value="mCurrentFocus=Window{123 u0 com.amazon.kindle/.Main}"), patch.object(sys,"argv",["tool","focus"]),contextlib.redirect_stdout(io.StringIO()) as out:
            reader.main()
        self.assertEqual(out.getvalue().strip(),"com.amazon.kindle")
        with patch.object(reader,"service_dump",return_value="none"),patch.object(sys,"argv",["tool","focus"]),contextlib.redirect_stderr(io.StringIO()),self.assertRaises(SystemExit):
            reader.main()
    def test_apk_checks_metadata_and_refusals(self):
        def result(value="", code=0):
            return subprocess.CompletedProcess([],code,value,"")
        cert=result(f"Signer #1 certificate SHA-256 digest: {apk.AMAZON_CERT_SHA256}\n")
        badging=result("package: name='com.amazon.kindle' versionCode='1' versionName='1.0'\nnative-code: 'arm64-v8a'\n")
        okay=result("uses-permission: name='android.permission.INTERNET'\n")
        with patch.object(apk,"run",side_effect=[cert,badging,okay]):
            self.assertEqual(apk.check(Path("synthetic.apk"),"apksigner","aapt"),("1.0","1",["arm64-v8a"]))
        for responses in ([result(code=1)], [result("Signer #1 certificate SHA-256 digest: "+"0"*64)],
                          [cert,result(code=1)], [cert,result("package: name='other' versionCode='1' versionName='1'")],
                          [cert,badging,result(code=1)], [cert,badging,result("permission: android.permission.SYSTEM")]):
            with self.subTest(responses=responses),patch.object(apk,"run",side_effect=responses),self.assertRaises(ValueError):
                apk.check(Path("synthetic.apk"),"apksigner","aapt")

if __name__=="__main__":
    unittest.main()

use dss_living_portraits::{
    assets::{self, Kind},
    prepare,
};
use serde_json::{Value, json};
use std::{
    fs,
    io::{Cursor, Write},
};
use tempfile::tempdir;
use zip::{ZipWriter, write::SimpleFileOptions};

fn glb(doc: &Value) -> Vec<u8> {
    let mut json = serde_json::to_vec(doc).unwrap();
    json.resize(json.len().next_multiple_of(4), b' ');
    let mut buf = b"glTF\x02\0\0\0".to_vec();
    let length = doc["buffers"][0]["byteLength"].as_u64().unwrap_or(4) as usize;
    buf.extend(((json.len() + 28 + length) as u32).to_le_bytes());
    buf.extend((json.len() as u32).to_le_bytes());
    buf.extend(b"JSON");
    buf.extend(json);
    buf.extend((length as u32).to_le_bytes());
    buf.extend(b"BIN\0");
    buf.resize(buf.len() + length, 0);
    buf
}

fn manifest(path: &str) -> Value {
    json!({"Version":3,"FileReferences":{"Moc":path,"Textures":["eye.png"],
        "Expressions":[{"Name":"微笑","File":"smile.exp3.json"}]}})
}

fn png() -> Vec<u8> {
    let mut data = Cursor::new(Vec::new());
    image::RgbaImage::new(2, 2)
        .write_to(&mut data, image::ImageFormat::Png)
        .unwrap();
    data.into_inner()
}

#[test]
fn portrait_is_tight_transparent_and_never_overwrites() {
    use dss_living_portraits::portrait::save_portrait;
    let dir = tempdir().unwrap();
    let file = dir.path().join("pose.png");
    assert!(save_portrait(&file, &png()).is_err());
    let mut image = image::RgbaImage::new(6, 7);
    image.put_pixel(1, 2, image::Rgba([10, 40, 190, 255]));
    image.put_pixel(4, 4, image::Rgba([255, 255, 255, 110]));
    let mut bytes = Cursor::new(Vec::new());
    image.write_to(&mut bytes, image::ImageFormat::Png).unwrap();
    bytes.get_mut().extend(b"private");
    save_portrait(&file, bytes.get_ref()).unwrap();
    let result = image::open(&file).unwrap().into_rgba8();
    assert_eq!(result.dimensions(), (4, 3));
    assert_eq!(result.get_pixel(1, 1)[3], 0);
    assert_eq!(result.get_pixel(3, 2)[3], 110);
    assert!(!fs::read(&file).unwrap().windows(7).any(|p| p == b"private"));
    assert!(save_portrait(&file, bytes.get_ref()).is_err());
    assert!(save_portrait(&file.with_extension("vrm"), bytes.get_ref()).is_err());
}

#[test]
fn live2d_directory_never_exposes_raw_resources() {
    let root = tempdir().unwrap();
    let path = root.path().join("双眼.model3.json");
    let data = manifest("head.moc3").to_string();
    fs::write(&path, &data).unwrap();
    fs::write(root.path().join("eye.png"), png()).unwrap();
    fs::write(root.path().join("smile.exp3.json"), "{}").unwrap();
    assert!(assets::inspect(&path).unwrap_err().contains("head.moc3"));
    fs::write(root.path().join("head.moc3"), b"MOC3-header").unwrap();
    let first = assets::inspect(root.path()).unwrap();
    assert!(first.binary.is_none());
    assert_eq!(first.info.kind, Kind::Live2d);
    assert_eq!(first.info.expressions, ["微笑"]);
    fs::write(root.path().join("head.moc3"), b"MOC3-other").unwrap();
    assert_ne!(first.info.key, assets::inspect(&path).unwrap().info.key);
    assert_eq!(fs::read_to_string(&path).unwrap(), data);
    for reference in [
        "../secret.moc3",
        "x/../head.moc3",
        "C:/file.moc3",
        "\\\\host\\file.moc3",
        "http://localhost/file.moc3",
    ] {
        fs::write(&path, manifest(reference).to_string()).unwrap();
        assert!(assets::inspect(&path).unwrap_err().contains("相对路径"));
    }
}

#[test]
fn live2d_archive_is_read_without_extracting() {
    let dir = tempdir().unwrap();
    let path = dir.path().join("test.zip");
    let mut zip = ZipWriter::new(fs::File::create(&path).unwrap());
    for (name, bytes) in [
        (
            "avatar/双眼.model3.json",
            manifest("./head.moc3").to_string().into_bytes(),
        ),
        ("avatar/head.moc3", b"MOC3-test".to_vec()),
        ("avatar/eye.png", png()),
        ("avatar/smile.exp3.json", b"{}".to_vec()),
    ] {
        zip.start_file(name, SimpleFileOptions::default()).unwrap();
        zip.write_all(&bytes).unwrap();
    }
    zip.finish().unwrap();
    let info = assets::inspect(&path).unwrap().info;
    assert_eq!(info.name, "双眼");
    assert_eq!(fs::read_dir(dir.path()).unwrap().count(), 1);
}

#[test]
fn reject_invalid_glb_and_external_resources() {
    let dir = tempdir().unwrap();
    let file = dir.path().join("body.vrm");
    let doc = json!({"asset":{"version":"2.0"},"nodes":[{}],"buffers":[{"byteLength":4}]});
    fs::write(&file, glb(&doc)).unwrap();
    assert!(assets::inspect(&file).unwrap_err().contains("普通 GLB"));
    let mut body = doc.clone();
    body["extensions"] = json!({"VRMC_vrm":{"specVersion":"1.0"}});
    fs::write(&file, glb(&body)).unwrap();
    assert!(assets::inspect(&file).unwrap_err().contains("hips"));
    let mut data = glb(&body);
    data.pop();
    fs::write(&file, data).unwrap();
    assert!(assets::inspect(&file).unwrap_err().contains("容器"));
    body["images"] = json!([{"uri":"file:///texture.png"}]);
    fs::write(&file, glb(&body)).unwrap();
    assert!(assets::inspect(&file).unwrap_err().contains("外部贴图"));
    body["images"] = json!([]);
    body["nodes"] = json!([{"children":[0]}]);
    fs::write(&file, glb(&body)).unwrap();
    assert!(assets::inspect(&file).unwrap_err().contains("循环"));
}

#[test]
fn animation_is_not_a_body() {
    let dir = tempdir().unwrap();
    let path = dir.path().join("wave.vrma");
    let mut doc = json!({"asset":{"version":"2.0"},"nodes":[{}],"buffers":[{"byteLength":40}],
        "bufferViews":[{"buffer":0,"byteLength":8},{"buffer":0,"byteOffset":8,"byteLength":32}],
        "accessors":[{"bufferView":0,"count":2,"type":"SCALAR","componentType":5126},
            {"bufferView":1,"count":2,"type":"VEC4","componentType":5126}],
        "extensions":{"VRMC_vrm_animation":{"specVersion":"1.0","humanoid":{"humanBones":{"hips":{"node":0}}}}},
        "animations":[{"channels":[{"sampler":0,"target":{"path":"rotation","node":0}}],"samplers":[{"input":0,"output":1}]}]});
    let mut valid = glb(&doc);
    let start = valid.len() - 40;
    for i in [4, 20, 36] {
        valid[start + i..start + i + 4].copy_from_slice(&1.0_f32.to_le_bytes());
    }
    fs::write(&path, valid).unwrap();
    assert_eq!(assets::inspect(&path).unwrap().info.kind, Kind::Vrma);
    assert!(prepare(vec![path.clone()]).err().unwrap().contains("搭配"));
    doc["accessors"][1]["count"] = json!(3);
    fs::write(&path, glb(&doc)).unwrap();
    assert!(assets::inspect(&path).unwrap_err().contains("缓冲区"));
    doc["accessors"][1]["count"] = json!(1);
    fs::write(&path, glb(&doc)).unwrap();
    assert!(assets::inspect(&path).unwrap_err().contains("轨道长度"));
    doc["animations"][0]["channels"] = json!([]);
    fs::write(&path, glb(&doc)).unwrap();
    assert!(assets::inspect(&path).unwrap_err().contains("缺少动作轨道"));
}

use super::{Asset, Kind, MAX_BYTES, MAX_JSON, Summary, bounded, metadata, read_file, texture};
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::{collections::HashSet, io::Cursor, path::Path};

fn check_name(name: &str) -> Result<(), String> {
    if name.is_empty()
        || name.contains([':', '\\', '\0'])
        || name.starts_with('/')
        || name.split('/').any(|part| {
            part.is_empty()
                || part == ".."
                || part.ends_with(' ')
                || (part != "." && part.ends_with('.'))
        })
    {
        return Err("Live2D 资源必须在模型目录内使用相对路径。".into());
    }
    Ok(())
}

fn one_entry(mut names: impl Iterator<Item = String>) -> Result<String, String> {
    let first = names.next().ok_or("未找到 .model3.json 运行清单。")?;
    if names.next().is_some() {
        return Err("发现多个角色，请单独选择一个 .model3.json。".into());
    }
    Ok(first)
}

pub fn directory(root: &Path) -> Result<Asset, String> {
    let names = std::fs::read_dir(root)
        .map_err(|_| "无法打开模型目录。")?
        .filter_map(|file| file.ok()?.file_name().into_string().ok())
        .filter(|name| name.to_lowercase().ends_with(".model3.json"));
    manifest(&root.join(one_entry(names)?))
}

pub fn manifest(path: &Path) -> Result<Asset, String> {
    let root = path.parent().ok_or("模型目录不可用。")?;
    let data = read_file(path, MAX_JSON)?;
    describe(
        path.file_name().unwrap().to_string_lossy().as_ref(),
        data,
        |name, limit| {
            let mut file = root.to_path_buf();
            for part in Path::new(name).components() {
                file.push(part);
                metadata(&file)?;
            }
            read_file(&file, limit)
        },
    )
}

pub fn archive(data: Vec<u8>) -> Result<Asset, String> {
    // Inspect entries in memory. Never extract user files onto disk.
    let mut zip =
        zip::ZipArchive::new(Cursor::new(data)).map_err(|_| "无法识别 Live2D 压缩包。")?;
    if zip.len() > 2048 {
        return Err("模型包文件数超出预算。".into());
    }
    let mut names = HashSet::new();
    let mut models = Vec::new();
    let mut remaining = MAX_BYTES;
    for i in 0..zip.len() {
        let file = zip.by_index_raw(i).map_err(|_| "压缩包目录无效。")?;
        let name = file.name().map_err(|_| "模型包文件名无效。")?;
        check_name(name.trim_end_matches('/'))?;
        if file.is_symlink() || file.enclosed_name().is_none() || !names.insert(name.to_lowercase())
        {
            return Err("模型包包含链接、越界或重名条目。".into());
        }
        remaining = remaining
            .checked_sub(file.size())
            .ok_or("模型包展开后超过试镜预算。")?;
        if !file.is_dir() && name.to_lowercase().ends_with(".model3.json") {
            models.push(name.into_owned());
        }
    }
    let main = one_entry(models.into_iter())?;
    let (root, name) = main
        .rsplit_once('/')
        .map_or(("", ""), |(dir, entry)| (dir, entry));
    let mut read = |rel: &str, limit: u64| {
        let path = if root.is_empty() {
            rel.to_owned()
        } else {
            format!("{root}/{rel}")
        };
        let file = zip
            .by_name(&path)
            .map_err(|_| "找不到压缩包内的模型资源。")?;
        bounded(file, limit)
    };
    let name = if name.is_empty() { main.as_str() } else { name };
    let data = read(name, MAX_JSON)?;
    describe(name, data, read)
}

fn describe(
    file: &str,
    bytes: Vec<u8>,
    mut read: impl FnMut(&str, u64) -> Result<Vec<u8>, String>,
) -> Result<Asset, String> {
    let doc: Value = serde_json::from_slice(&bytes).map_err(|_| "Live2D 清单不是有效的 JSON。")?;
    if doc["Version"] != 3 {
        return Err("需要 Live2D Cubism 3 格式的运行清单。".into());
    }
    let refs = &doc["FileReferences"];
    let mut hash = Sha256::new();
    hash.update(&bytes);
    let mut remaining = MAX_BYTES - bytes.len() as u64;
    let mut count = 0;
    let mut load = |path: &Value, suffix: &str| -> Result<Vec<u8>, String> {
        let name = path.as_str().ok_or("清单中缺少资源名。")?;
        check_name(name)?;
        let name = name.trim_start_matches("./");
        check_name(name)?;
        count += 1;
        if count > 2048 || !name.to_lowercase().ends_with(suffix) {
            return Err(format!("请检查 {suffix} 资源和文件数量。"));
        }
        let limit = if suffix.ends_with(".json") {
            MAX_JSON
        } else {
            MAX_BYTES
        };
        let bytes =
            read(name, remaining.min(limit)).map_err(|err| format!("请检查 {name}。{err}"))?;
        remaining -= bytes.len() as u64;
        hash.update(name.as_bytes());
        hash.update(&bytes);
        Ok(bytes)
    };
    if !load(&refs["Moc"], ".moc3")?.starts_with(b"MOC3") {
        return Err("缺少有效的 .moc3 模型。".into());
    }
    let textures = refs["Textures"]
        .as_array()
        .filter(|v| !v.is_empty())
        .ok_or("缺少模型贴图。")?;
    let mut total = 0;
    for tex in textures {
        texture(&load(tex, ".png")?, &mut total)?;
    }
    let mut out = Summary::new(
        Kind::Live2d,
        "Live2D",
        &file[..file.len() - ".model3.json".len()],
        &bytes,
    );
    let mut check_json = |value: &Value, ext: &str| -> Result<Value, String> {
        let bytes = load(value, ext)?;
        serde_json::from_slice(&bytes).map_err(|_| format!("请检查 {ext} 的 JSON 内容。"))
    };
    for (kind, suffix) in [
        ("Physics", ".physics3.json"),
        ("Pose", ".pose3.json"),
        ("UserData", ".userdata3.json"),
        ("DisplayInfo", ".cdi3.json"),
    ] {
        if let Some(path) = refs.get(kind) {
            check_json(path, suffix)?;
        }
    }
    if let Some(values) = refs["Expressions"].as_array() {
        for item in values {
            check_json(&item["File"], ".exp3.json")?;
            if let Some(id) = item["Name"].as_str() {
                out.expressions.push(id.to_owned());
            }
        }
    }
    if let Some(groups) = refs["Motions"].as_object() {
        for (group, items) in groups {
            let clips = items.as_array().ok_or("动作分组格式无效。")?;
            for item in clips {
                check_json(&item["File"], ".motion3.json")?;
                if let Some(path) = item.get("Sound") {
                    check_name(path.as_str().ok_or("音频引用无效。")?)?;
                }
            }
            if !clips.is_empty() {
                out.actions.push(group.clone());
            }
        }
    }
    out.notes.push(
        "仅核对资源清单。模型参数、动作效果与授权需另行确认，当前未加载 Cubism Core。".into(),
    );
    out.key = format!("{:x}", hash.finalize());
    Ok(Asset {
        info: out,
        binary: None,
    })
}

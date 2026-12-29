//! Local-only admission of the exact bytes that a renderer will receive.
mod glb;
mod live2d;

use image::ImageReader;
use serde::Serialize;
use sha2::{Digest, Sha256};
use std::{
    fs,
    io::{Cursor, Read},
    path::Path,
};

const MIB: u64 = 1 << 20;
const MAX_BYTES: u64 = 256 * MIB;
const MAX_JSON: u64 = 16 * MIB;

#[derive(Clone, Copy, Debug, Serialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum Kind {
    Vrm,
    Vrma,
    Live2d,
}

#[derive(Clone, Debug, Serialize)]
pub struct Summary {
    pub kind: Kind,
    pub key: String,
    pub name: String,
    pub format: String,
    pub authors: Vec<String>,
    pub usage: Vec<String>,
    pub expressions: Vec<String>,
    pub actions: Vec<String>,
    pub notes: Vec<String>,
}

impl Summary {
    fn new(kind: Kind, format: &str, name: &str, bytes: &[u8]) -> Self {
        Self {
            kind,
            name: name.chars().take(120).collect(),
            format: format.into(),
            key: format!("{:x}", Sha256::digest(bytes)),
            authors: Vec::new(),
            usage: Vec::new(),
            expressions: Vec::new(),
            actions: Vec::new(),
            notes: Vec::new(),
        }
    }
}

#[derive(Debug)]
pub struct Asset {
    pub info: Summary,
    // Never pass uninspected paths, raw archives or Live2D sources to a webview.
    pub binary: Option<Vec<u8>>,
}

fn metadata(path: &Path) -> Result<fs::Metadata, String> {
    let meta = fs::symlink_metadata(path).map_err(|_| "文件缺失或无权访问。")?;
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        if meta.file_attributes() & 0x400 != 0 {
            return Err("请选择原件，模型目录不能包含重解析点。".into());
        }
    }
    if meta.is_symlink() {
        return Err("请选择原件，模型目录不能包含符号链接。".into());
    }
    Ok(meta)
}

fn bounded(mut input: impl Read, limit: u64) -> Result<Vec<u8>, String> {
    let mut data = Vec::new();
    input
        .by_ref()
        .take(limit + 1)
        .read_to_end(&mut data)
        .map_err(|_| "读取模型资源失败。")?;
    if data.len() as u64 > limit {
        return Err("模型资源超出本地试镜预算。".into());
    }
    Ok(data)
}

fn read_file(path: &Path, limit: u64) -> Result<Vec<u8>, String> {
    let stat = metadata(path)?;
    if !stat.is_file() || stat.len() > limit {
        return Err("请选择不超出试镜大小限制的普通文件。".into());
    }
    bounded(
        fs::File::open(path).map_err(|_| "无法打开模型文件。")?,
        limit,
    )
}

fn texture(data: &[u8], total: &mut u64) -> Result<(), String> {
    let (w, h) = ImageReader::new(Cursor::new(data))
        .with_guessed_format()
        .map_err(|_| "无法识别贴图。")?
        .into_dimensions()
        .map_err(|_| "贴图损坏或格式不受支持。")?;
    if w == 0 || h == 0 || w > 8192 || h > 8192 {
        return Err("贴图尺寸无效或单边超过 8192。".into());
    }
    *total += w as u64 * h as u64;
    if *total > 96 * MIB {
        return Err("贴图总像素超过试镜预算。".into());
    }
    Ok(())
}

pub fn inspect(path: &Path) -> Result<Asset, String> {
    let file = path
        .file_name()
        .and_then(|s| s.to_str())
        .ok_or("请选择模型文件或目录。")?;
    let name = file.to_ascii_lowercase();
    if metadata(path)?.is_dir() {
        return live2d::directory(path);
    }
    if name.ends_with(".model3.json") {
        return live2d::manifest(path);
    }
    if name.ends_with(".zip") {
        return live2d::archive(read_file(path, MAX_BYTES)?);
    }
    if name.ends_with(".vrm") || name.ends_with(".vrma") {
        let bytes = read_file(path, MAX_BYTES)?;
        let info = glb::describe(file, &bytes, name.ends_with(".vrma"))?;
        return Ok(Asset {
            info,
            binary: Some(bytes),
        });
    }
    Err("请选择 VRM 角色、VRMA 动作或 Live2D 运行包。普通 GLB、FBX 和立绘不能直接试镜。".into())
}

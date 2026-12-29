use image::{GenericImageView, ImageFormat, ImageReader};
use std::{
    fs::OpenOptions,
    io::{Cursor, Write},
    path::Path,
};

/// Only visible pixels are copied. No model chunks, file names or source metadata.
pub fn save_portrait(path: &Path, bytes: &[u8]) -> Result<(), String> {
    if !path
        .extension()
        .is_some_and(|ext| ext.eq_ignore_ascii_case("png"))
    {
        return Err("请选择新的 PNG 文件名。".into());
    }
    if bytes.len() > 32 * 1024 * 1024 {
        return Err("画面过大，请缩小试镜窗口后重试。".into());
    }
    let (w, h) = ImageReader::with_format(Cursor::new(bytes), ImageFormat::Png)
        .into_dimensions()
        .map_err(|_| "表情图片无效。")?;
    if w == 0 || h == 0 || w as u64 * h as u64 > 16 * 1024 * 1024 {
        return Err("画面尺寸无效，请缩小试镜窗口。".into());
    }
    let image = image::load_from_memory_with_format(bytes, ImageFormat::Png)
        .map_err(|_| "无法读取表情画面。")?;
    let (mut left, mut top, mut right, mut bottom) = (w, h, 0, 0);
    for (x, y, p) in image.pixels() {
        if p[3] > 0 {
            left = left.min(x);
            top = top.min(y);
            right = right.max(x);
            bottom = bottom.max(y);
        }
    }
    if left == w {
        return Err("角色不在镜头内。".into());
    }
    let mut result = Cursor::new(Vec::new());
    image
        .crop_imm(left, top, right - left + 1, bottom - top + 1)
        .write_to(&mut result, ImageFormat::Png)
        .map_err(|_| "表情编码失败。")?;
    let mut file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(path)
        .map_err(|_| "请更换文件名或保存目录，已有文件不会被覆盖。".to_string())?;
    file.write_all(result.get_ref())
        .and_then(|_| file.sync_all())
        .map_err(|_| "写入表情失败，请检查磁盘空间。".into())
}

#![cfg_attr(target_os = "windows", windows_subsystem = "windows")]

use dss_living_portraits::{Rehearsal, assets::Asset, prepare};
use std::{path::PathBuf, sync::Mutex};
use tauri::{State, ipc::Response};

type Files = Mutex<Vec<Asset>>;

#[tauri::command]
async fn choose(files: State<'_, Files>, startup: bool) -> Result<Option<Rehearsal>, String> {
    let mut paths: Vec<_> = if startup {
        std::env::args_os().skip(1).map(PathBuf::from).collect()
    } else {
        Vec::new()
    };
    if paths.is_empty() {
        if startup {
            return Ok(None);
        }
        let Some(picks) = rfd::AsyncFileDialog::new()
            .set_title("选择一或两个角色，可附加一个 VRMA 动作")
            .add_filter(
                "VRM、VRMA 或 Live2D 模型包",
                &["vrm", "vrma", "json", "zip"],
            )
            .pick_files()
            .await
        else {
            return Ok(None);
        };
        paths = picks.into_iter().map(|p| p.path().to_owned()).collect();
    }
    let (show, cast) = prepare(paths)?;
    *files.lock().map_err(|_| "模型已释放")? = cast;
    Ok(Some(show))
}

// The webview only receives validated, embedded assets. It never supplies a path.
#[tauri::command]
fn asset(files: State<'_, Files>, slot: usize, key: String) -> Result<Response, String> {
    let mut guard = files.lock().map_err(|_| "模型已释放")?;
    let bytes = guard
        .get_mut(slot)
        .filter(|a| a.info.key == key)
        .and_then(|a| a.binary.take())
        .ok_or("模型已变更，请重新选择。")?;
    Ok(Response::new(bytes))
}

#[tauri::command]
async fn export_portrait(request: tauri::ipc::Request<'_>) -> Result<bool, String> {
    let tauri::ipc::InvokeBody::Raw(data) = request.body() else {
        return Err("没有可保存的画面。".into());
    };
    let Some(file) = rfd::AsyncFileDialog::new()
        .set_title("仅保存当前表情，不发送")
        .add_filter("透明表情", &["png"])
        .set_file_name("表情.png")
        .save_file()
        .await
    else {
        return Ok(false);
    };
    dss_living_portraits::portrait::save_portrait(file.path(), data)?;
    Ok(true)
}

fn main() {
    tauri::Builder::default()
        .manage(Files::default())
        .invoke_handler(tauri::generate_handler![choose, asset, export_portrait])
        .run(tauri::generate_context!())
        .expect("无法启动角色试镜窗口");
}

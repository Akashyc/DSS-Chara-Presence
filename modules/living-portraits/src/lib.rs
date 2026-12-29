pub mod assets;
pub mod performance;
pub mod portrait;

use assets::{Asset, Kind, Summary};
use performance::Audition;
use serde::Serialize;
use std::path::PathBuf;

#[derive(Serialize)]
pub struct Rehearsal {
    models: Vec<Summary>,
    audition: Audition,
}

pub fn prepare(paths: Vec<PathBuf>) -> Result<(Rehearsal, Vec<Asset>), String> {
    if !(1..=3).contains(&paths.len()) {
        return Err("请选择一或两个角色，另可选一个 VRMA 动作。".into());
    }
    let mut cast = Vec::new();
    let mut motion = None;
    for path in paths {
        let asset = assets::inspect(&path)?;
        if asset.info.kind == Kind::Vrma {
            if motion.replace(asset).is_some() {
                return Err("一次只能试演一个 VRMA 动作。".into());
            }
        } else {
            cast.push(asset);
        }
    }
    if cast.is_empty() || cast.len() > 2 {
        return Err("VRMA 是动作，需要搭配一或两个 VRM 角色。".into());
    }
    if let Some(clip) = motion {
        if !cast.iter().any(|a| a.info.kind == Kind::Vrm) {
            return Err("VRMA 动作需要搭配 VRM 角色。".into());
        }
        cast.push(clip);
    }
    let models = cast.iter().map(|a| a.info.clone()).collect();
    Ok((
        Rehearsal {
            models,
            audition: Audition::welcome(),
        },
        cast,
    ))
}

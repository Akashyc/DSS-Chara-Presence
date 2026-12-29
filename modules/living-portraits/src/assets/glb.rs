use super::{Kind, MAX_JSON, Summary, texture};
use serde_json::Value;
use std::collections::{BTreeMap, HashSet};

fn integer(buf: &[u8]) -> usize {
    u32::from_le_bytes(buf[..4].try_into().unwrap()) as usize
}

fn chunk<'a>(rest: &mut &'a [u8], tag: &[u8]) -> Result<&'a [u8], String> {
    if rest.len() < 8 || &rest[4..8] != tag {
        return Err("GLB 缺少必要的数据块。".into());
    }
    let len = integer(rest);
    if !len.is_multiple_of(4) || len > rest.len() - 8 {
        return Err("GLB 数据块长度无效。".into());
    }
    let (body, next) = rest[8..].split_at(len);
    *rest = next;
    Ok(body)
}

fn list(value: &Value) -> &[Value] {
    value.as_array().map_or(&[], Vec::as_slice)
}

fn index(value: &Value, limit: usize) -> Result<usize, String> {
    value
        .as_u64()
        .and_then(|v| usize::try_from(v).ok())
        .filter(|v| *v < limit)
        .ok_or_else(|| "模型资源索引或长度超出范围。".into())
}

fn validate_resources(json: &Value, bin: &[u8]) -> Result<(), String> {
    let buffers = list(&json["buffers"]);
    if buffers.len() != 1
        || buffers[0].get("uri").is_some()
        || index(&buffers[0]["byteLength"], bin.len() + 1)? == 0
    {
        return Err("试镜仅接受内嵌数据的完整模型。".into());
    }
    let bin = &bin[..index(&buffers[0]["byteLength"], bin.len() + 1)?];
    let mut views = Vec::new();
    for view in list(&json["bufferViews"]) {
        index(&view["buffer"], 1)?;
        let from = view
            .get("byteOffset")
            .map(|v| index(v, bin.len() + 1))
            .transpose()?
            .unwrap_or(0);
        let len = index(&view["byteLength"], bin.len() - from + 1)?;
        views.push(&bin[from..from + len]);
    }
    let mut pixels = 0;
    for image in list(&json["images"]) {
        if image.get("uri").is_some() {
            return Err("不加载外部贴图，请选择内嵌贴图的模型。".into());
        }
        let i = index(&image["bufferView"], views.len())?;
        texture(views[i], &mut pixels)?;
    }
    let mut samples = 0;
    for accessor in list(&json["accessors"]) {
        let n = index(&accessor["count"], 4_000_001)?;
        let width = match accessor["type"].as_str() {
            Some("SCALAR") => 1,
            Some("VEC2") => 2,
            Some("VEC3") => 3,
            Some("VEC4" | "MAT2") => 4,
            Some("MAT3") => 9,
            Some("MAT4") => 16,
            _ => return Err("顶点或动画数据格式无效。".into()),
        };
        samples += n * width;
        if samples > 64_000_000 {
            return Err("模型数据量超过试镜预算。".into());
        }
        if n == 0 {
            return Err("缺少顶点或动画数据。".into());
        }
        let component_bytes = match accessor["componentType"].as_u64() {
            Some(5120 | 5121) => 1,
            Some(5122 | 5123) => 2,
            Some(5125 | 5126) => 4,
            _ => return Err("模型数据分量无效。".into()),
        };
        if let Some(view) = accessor.get("bufferView") {
            let i = index(view, views.len())?;
            let offset = accessor
                .get("byteOffset")
                .map(|v| index(v, views[i].len() + 1))
                .transpose()?
                .unwrap_or(0);
            let span = width * component_bytes;
            let stride = json["bufferViews"][i]
                .get("byteStride")
                .map(|s| index(s, 253))
                .transpose()?
                .unwrap_or(span);
            if stride < span || offset + (n - 1) * stride + span > views[i].len() {
                return Err("顶点或动画数据超出缓冲区。".into());
            }
        }
        if let Some(sparse) = accessor.get("sparse") {
            let count = index(&sparse["count"], n + 1)?;
            if count == 0 {
                return Err("稀疏数据为空。".into());
            }
            for key in ["indices", "values"] {
                index(&sparse[key]["bufferView"], views.len())?;
            }
        }
    }
    Ok(())
}

// Reject cyclic or multiply parented graphs before a renderer walks them.
fn parents(nodes: &[Value]) -> Result<Vec<Option<usize>>, String> {
    if nodes.is_empty() || nodes.len() > 8192 {
        return Err("模型节点数无效。".into());
    }
    let mut parents = vec![None; nodes.len()];
    for (i, node) in nodes.iter().enumerate() {
        for child in list(&node["children"]) {
            if parents[index(child, nodes.len())?].replace(i).is_some() {
                return Err("同一个节点有多个父级。".into());
            }
        }
    }
    for i in 0..nodes.len() {
        let mut cursor = Some(i);
        for _ in 0..128 {
            cursor = cursor.and_then(|p| parents[p]);
            if cursor.is_none() {
                break;
            }
        }
        if cursor.is_some() {
            return Err("模型节点循环或层级过深。".into());
        }
    }
    Ok(parents)
}

fn humanoid(doc: &Value, nodes: &[Option<usize>]) -> Result<(), String> {
    let mut bones = BTreeMap::new();
    let mut used = HashSet::new();
    let mut check = |name: &str, item: &Value| -> Result<(), String> {
        let i = index(&item["node"], nodes.len())?;
        if !used.insert(i) || bones.insert(name.to_owned(), i).is_some() {
            return Err("人形骨骼重复绑定。".into());
        }
        Ok(())
    };
    if let Some(map) = doc.as_object() {
        for (name, item) in map {
            check(name, item)?;
        }
    } else {
        for item in list(doc) {
            check(item["bone"].as_str().ok_or("骨骼名称缺失。")?, item)?;
        }
    }
    for chain in [
        ["hips", "spine", "head", ""],
        ["hips", "leftUpperLeg", "leftLowerLeg", "leftFoot"],
        ["hips", "rightUpperLeg", "rightLowerLeg", "rightFoot"],
        ["spine", "leftUpperArm", "leftLowerArm", "leftHand"],
        ["spine", "rightUpperArm", "rightLowerArm", "rightHand"],
    ] {
        let mut ancestor = None;
        for bone in chain.into_iter().filter(|s| !s.is_empty()) {
            let &i = bones
                .get(bone)
                .ok_or_else(|| format!("缺少必要骨骼 {bone}。"))?;
            let mut cursor = nodes[i];
            while cursor.is_some() && cursor != ancestor {
                cursor = nodes[cursor.unwrap()];
            }
            if cursor != ancestor {
                return Err(format!("骨骼层级无效，检查 {bone}。"));
            }
            ancestor = Some(i);
        }
    }
    Ok(())
}

pub fn describe(file: &str, bytes: &[u8], motion: bool) -> Result<Summary, String> {
    if bytes.len() < 20
        || &bytes[..4] != b"glTF"
        || integer(&bytes[4..]) != 2
        || integer(&bytes[8..]) != bytes.len()
    {
        return Err("文件不是完整的 GLB 2.0 容器。".into());
    }
    let mut rest = &bytes[12..];
    let data = chunk(&mut rest, b"JSON")?;
    if data.len() as u64 > MAX_JSON {
        return Err("模型描述文件过大。".into());
    }
    let root: Value = serde_json::from_slice(data).map_err(|_| "无法读取 GLB 内的 JSON。")?;
    let bin = chunk(&mut rest, b"BIN\0")?;
    if !rest.is_empty() || root["asset"]["version"] != "2.0" {
        return Err("不支持此模型的数据版本。".into());
    }
    let ext = &root["extensions"];
    if motion != ext["VRMC_vrm_animation"].is_object() {
        return Err("角色与动作格式不一致，请分别选择 VRM 身体与 VRMA 动作。".into());
    }
    if !motion && !ext["VRMC_vrm"].is_object() && !ext["VRM"].is_object() {
        return Err("普通 GLB 缺少 VRM 角色扩展。".into());
    }
    validate_resources(&root, bin)?;
    let nodes = parents(list(&root["nodes"]))?;
    if motion {
        let a = &ext["VRMC_vrm_animation"];
        if a["specVersion"] != "1.0" || list(&root["animations"]).is_empty() {
            return Err("缺少可用的 VRMA 1.0 动作信息。".into());
        }
        let mut bindings = BTreeMap::new();
        let mut bind = |binding: &Value, action| -> Result<(), String> {
            let i = index(&binding["node"], nodes.len())?;
            if bindings.insert(i, action).is_some() {
                return Err("动作节点被重复绑定。".into());
            }
            Ok(())
        };
        if let Some(bones) = a["humanoid"]["humanBones"].as_object() {
            for (key, binding) in bones {
                bind(binding, if key == "hips" { "hips" } else { "rotation" })?;
            }
        }
        for group in ["preset", "custom"] {
            if let Some(expressions) = a["expressions"][group].as_object() {
                for binding in expressions.values() {
                    bind(binding, "translation")?;
                }
            }
        }
        if let Some(eyes) = a.get("lookAt") {
            bind(eyes, "rotation")?;
        }
        let anim = &root["animations"][0];
        let channels = list(&anim["channels"]);
        let samplers = list(&anim["samplers"]);
        let accessors = list(&root["accessors"]);
        if channels.is_empty() || bindings.is_empty() {
            return Err("VRMA 缺少动作轨道或节点绑定。".into());
        }
        for channel in channels {
            let data = &samplers[index(&channel["sampler"], samplers.len())?];
            let input = &accessors[index(&data["input"], accessors.len())?];
            let output = &accessors[index(&data["output"], accessors.len())?];
            let target = &channel["target"];
            let i = index(&target["node"], nodes.len())?;
            if let Some(p) = bindings.get(&i)
                && *p != "hips"
                && target["path"] != *p
            {
                return Err("动作与节点绑定类型不匹配。".into());
            }
            let kind = match target["path"].as_str() {
                Some("translation") => "VEC3",
                Some("rotation") => "VEC4",
                _ => return Err("暂不支持此 VRMA 轨道。".into()),
            };
            let multiplier = if data["interpolation"] == "CUBICSPLINE" {
                3
            } else {
                1
            };
            if input["type"] != "SCALAR"
                || input["componentType"] != 5126
                || output["type"] != kind
                || output["count"] != input["count"].as_u64().unwrap_or_default() * multiplier
            {
                return Err("动作采样时点与轨道长度不一致。".into());
            }
        }
        return Ok(Summary::new(Kind::Vrma, "VRMA 1.0", file, bytes));
    }
    let (body, format) = if let Some(v) = ext.get("VRMC_vrm") {
        if v["specVersion"] != "1.0" {
            return Err("暂不支持这个 VRM 版本。".into());
        }
        (v, "VRM 1.0")
    } else {
        (&ext["VRM"], "VRM 0.x")
    };
    humanoid(&body["humanoid"]["humanBones"], &nodes)?;
    if list(&root["meshes"]).is_empty() || list(&root["scenes"]).is_empty() {
        return Err("模型没有可显示的场景或网格。".into());
    }
    let meta = &body["meta"];
    let name = meta["name"]
        .as_str()
        .or(meta["title"].as_str())
        .unwrap_or(file);
    let mut out = Summary::new(Kind::Vrm, format, name, bytes);
    for v in list(&meta["authors"]).iter().chain(meta.get("author")) {
        if let Some(author) = v.as_str() {
            out.authors.push(author.chars().take(120).collect());
        }
    }
    for (k, label) in [
        ("avatarPermission", "使用者"),
        ("allowedUserName", "使用者"),
        ("commercialUsage", "商用"),
        ("allowRedistribution", "再分发"),
        ("modification", "改作"),
        ("licenseName", "许可"),
    ] {
        if let Some(value) = meta.get(k).filter(|v| v.is_boolean() || v.is_string()) {
            out.usage.push(format!(
                "{label} · {}",
                value
                    .as_str()
                    .unwrap_or(if value == true { "是" } else { "否" })
            ));
        }
    }
    if out.usage.is_empty() {
        out.notes.push("使用范围未标明，请向作者核实。".into());
    }
    for group in ["preset", "custom"] {
        if let Some(map) = body["expressions"][group].as_object() {
            out.expressions.extend(map.keys().cloned());
        }
    }
    for expr in list(&body["blendShapeMaster"]["blendShapeGroups"]) {
        if let Some(id) = expr["presetName"].as_str().or(expr["name"].as_str()) {
            out.expressions.push(id.to_owned());
        }
    }
    out.actions.push("转头".into());
    out.actions.push("招呼".into());
    if body["lookAt"].is_object() || body["firstPerson"].is_object() {
        out.actions.push("注视".into());
    } else {
        out.notes.push("缺少视线配置，改用转头。".into());
    }
    if !out.expressions.iter().any(|s| {
        matches!(
            s.as_str(),
            "aa" | "a" | "ih" | "i" | "ou" | "u" | "ee" | "e" | "oh" | "o"
        )
    }) {
        out.notes.push("没有标准口型，保留动作。".into());
    }
    Ok(out)
}

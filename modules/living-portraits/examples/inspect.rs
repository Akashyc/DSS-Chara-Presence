use std::path::PathBuf;
fn main() -> Result<(), String> {
    let paths = std::env::args_os().skip(1).map(PathBuf::from).collect();
    let (rehearsal, _) = dss_living_portraits::prepare(paths)?;
    println!("{}", serde_json::to_string(&rehearsal).unwrap());
    Ok(())
}

// The bin\javac.exe of the JDK that scripts/merapi-jdk.sh makes on Windows, where a shell script cannot be the javac of
// a JDK: appends its arguments to the file of MERAPI_INVOCATIONS, then runs ..\merapi\javac.exe, a copy of Merapi (under
// the name javac, it speaks like javac). Built by scripts/build-merapi.sh.
use std::io::Write;
use std::process::{Command, exit};

fn main() {
    let args: Vec<_> = std::env::args_os().skip(1).collect();
    if let Some(file) = std::env::var_os("MERAPI_INVOCATIONS").filter(|file| !file.is_empty()) {
        let line = args.iter().map(|arg| arg.to_string_lossy()).collect::<Vec<_>>().join(" ") + "\n";
        if let Ok(mut log) = std::fs::OpenOptions::new().append(true).create(true).open(file) {
            let _ = log.write_all(line.as_bytes());
        }
    }
    let exe = std::env::current_exe().expect("path of this executable");
    let merapi = exe.parent().and_then(|bin| bin.parent()).expect("home of the JDK").join("merapi").join("javac.exe");
    match Command::new(&merapi).args(&args).status() {
        Ok(status) => exit(status.code().unwrap_or(1)),
        Err(error) => {
            eprintln!("error: cannot run {}: {error}", merapi.display());
            exit(3);
        }
    }
}

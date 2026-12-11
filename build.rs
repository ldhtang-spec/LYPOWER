fn main() {
    #[cfg(target_os = "windows")]
    {
        if std::path::Path::new("assets/lypower.ico").exists() {
            let mut res = winresource::WindowsResource::new();
            res.set_icon("assets/lypower.ico");
            res.set("ProductName", "乐游指纹浏览器 (LYPOWER)");
            res.set("FileDescription", "乐游指纹浏览器 (LYPOWER) - 使用 Rust 编写的轻量级指纹浏览器管理端");
            res.set("LegalCopyright", "MIT License");
            let _ = res.compile();
        }
    }
}

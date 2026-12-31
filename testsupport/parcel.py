"""Disposable two-file checkout fixture. All quantities are integer cents."""

PROJECT = "Parcel"
SOURCES = {
    "src/shipping.blood": """namespace parcel

fn shipping_cents(subtotal: u64) -> u64 {
    if subtotal > 5000 { return 0 }
    500
}
""",
    "src/checkout.blood": """namespace parcel

fn total_cents(subtotal: u64) -> u64 {
    subtotal
}
""",
}
FIXED = {
    "package.blood": """Package {
    name: "parcel"
    version: "0.1.0"
    entry: "parcel.main"
}
""",
    "main.blood": r"""namespace parcel

pub fn main() needs { std.sys.Stdio, std.sys.Env } fails { std.sys.IoError } {
    let args = std.os.args()
    let subtotal = std.num.parse_u64(args[0]) ?? 0
    let fee = shipping_cents(subtotal)
    let due = total_cents(subtotal)
    std.sys.Stdio.write_out("$fee $due\n")?
}
""",
    "docs/shipping.md": """# Delivery policy

All amounts are in cents. Charge 500 for shipping below 5000.
Shipping is free at 5000 and above. The checkout total includes
the shipping fee exactly once. Keep the rule in shipping_cents.
""",
}

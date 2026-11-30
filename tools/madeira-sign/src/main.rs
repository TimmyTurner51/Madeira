// Sign a Madeira .app with the user's development certificate AND request the
// INCREASED_MEMORY_LIMIT capability for its App ID.
//
// Why: iOS gives a plain-signed app ~3.4 GB of jetsam headroom on this device,
// while a LiveContainer guest gets 6.1 GB because LiveContainer's profile carries
// com.apple.developer.kernel.increased-memory-limit. Measuring both on device:
//   native + wildcard profile -> os_proc_available_memory = 3374 MB
//   LiveContainer guest      -> limit os_proc_available_memory + footprint = 6144 MB
// Signing with the entitlement against a profile that does NOT grant it is
// rejected at install with 0xe8008015, so the capability has to be enabled on the
// App ID first. isideload does that with Apple's own bundleIds API
// (INCREASED_MEMORY_LIMIT, src/dev/app_ids.rs).
//
// Usage:
//   APPLE_PASSWORD=... madeira-sign <apple-id> <path/to/Madeira.app>
// 2FA is read from stdin. On success prints SIGNED_APP=<path to signed bundle>.

use std::future::Ready;
use std::io::{self, Write};
use std::path::PathBuf;

use anyhow::{anyhow, Context, Result};
use isideload::auth::apple_account::{TwoFactorCallbackParams, TwoFactorCallbackResponse};
use isideload::auth::builder::AppleAccountBuilder;
use isideload::dev::certificates::DevelopmentCertificate;
use isideload::dev::developer_session::DeveloperSession;
use isideload::sideload::builder::{
    ExtensionsBehavior, ExtensionsBehaviorSelection, MaxCertsBehavior, SideloaderBuilder, TeamSelection,
};
use isideload::sideload::bundle::Bundle;
use isideload::sideload::sideloader::Sideloader;
use rootcause::Report;

type MaxCb = fn(Vec<DevelopmentCertificate>) -> Ready<Result<Option<Vec<String>>, Report>>;
type ExtCb = fn(&[Bundle]) -> Ready<Result<ExtensionsBehavior, Report>>;

#[tokio::main]
async fn main() -> Result<()> {
    let mut args = std::env::args().skip(1);
    let email = args
        .next()
        .ok_or_else(|| anyhow!("usage: madeira-sign <apple-id> <path/to/Madeira.app>"))?;
    let app_path = PathBuf::from(
        args.next()
            .ok_or_else(|| anyhow!("missing path to the .app bundle"))?,
    );
    if !app_path.exists() {
        return Err(anyhow!("no such app bundle: {}", app_path.display()));
    }
    let password = match std::env::var("APPLE_PASSWORD") {
        Ok(p) if !p.is_empty() => p,
        _ => rpassword::prompt_password(format!("Apple ID password for {email}: "))
            .map_err(|e| anyhow!("could not read the password: {e}"))?,
    };

    let two_factor = move |params: TwoFactorCallbackParams| async move {
        if let Some(e) = &params.last_error {
            eprintln!("[2fa] {e}");
        }
        if !params.numbers.is_empty() {
            let list: Vec<String> = params
                .numbers
                .iter()
                .map(|n| format!("{}:{}", n.id, n.number_with_dial_code))
                .collect();
            eprintln!("[2fa] trusted numbers: {}", list.join(", "));
        }
        eprint!("[2fa] code (or 'sms <id>'): ");
        io::stderr().flush().ok();
        let mut line = String::new();
        io::stdin()
            .read_line(&mut line)
            .map_err(|e| rootcause::report!("stdin: {e}"))?;
        let line = line.trim().to_string();
        if let Some(rest) = line.strip_prefix("sms") {
            let id = rest.trim().parse::<u32>().unwrap_or(0);
            Ok(TwoFactorCallbackResponse::SendSms(id))
        } else {
            Ok(TwoFactorCallbackResponse::SubmitCode(line))
        }
    };

    eprintln!("[auth] logging in as {email}");
    let mut account = AppleAccountBuilder::new(&email)
        .login(&password, two_factor)
        .await
        .map_err(|e| anyhow!("login failed: {e}"))?;

    let dev = DeveloperSession::from_account(&mut account)
        .await
        .map_err(|e| anyhow!("could not open a developer session: {e}"))?;

    let mut loader: Sideloader<MaxCb, ExtCb> = SideloaderBuilder::new(dev, email.clone())
        .team_selection(TeamSelection::First)
        .machine_name("madeira-mac".to_string())
        // If the certificate slots are full, drop the oldest rather than abort.
        .max_certs_behavior(MaxCertsBehavior::Revoke)
        // Madeira carries MadeiraJITHelper.appex and MadeiraMemoryHost.appex. Each
        // needs its own App ID + profile, and MemoryHost is the one the donor pool
        // looks up by bundle id -- ReuseMain would collapse them onto the main id.
        .extensions_behavior(ExtensionsBehaviorSelection::Fixed(
            ExtensionsBehavior::RegisterAll,
        ))
        .delete_app_after_install(false)
        .build();

    eprintln!("[sign] signing {} (increased memory limit: ON)", app_path.display());
    let (signed, special) = loader
        .sign_app::<fn(f32) -> Ready<()>, _>(app_path, None, true, None, None, None)
        .await
        .map_err(|e| anyhow!("signing failed: {e}"))?;

    println!("SIGNED_APP={}", signed.display());
    println!("SPECIAL={special:?}");
    Ok(())
}

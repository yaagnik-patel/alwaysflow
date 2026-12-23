# Homebrew cask template, filled at release: the Release workflow sets `version`
# and `sha256` (the SHA-256 of AlwaysFlow-macOS.dmg as listed in SHA256SUMS) and
# attaches the filled alwaysflow.rb to the release. The zero placeholder below
# never matches a real download, so an unfilled cask fails closed.
cask "alwaysflow" do
  version "0.0.0"
  sha256 "0000000000000000000000000000000000000000000000000000000000000000"

  url "https://github.com/yaagnik-patel/alwaysflow/releases/download/v#{version}/AlwaysFlow-macOS.dmg",
      verified: "github.com/yaagnik-patel/alwaysflow/"
  name "AlwaysFlow"
  desc "Open-source voice and screen agent that clicks and types in your apps"
  homepage "https://alwaysflow.run/"

  livecheck do
    url :url
    strategy :github_latest
  end

  depends_on arch: :arm64
  depends_on macos: ">= :sonoma"

  app "AlwaysFlow.app"

  zap trash: [
    "~/.config/alwaysflow",
    "~/.alwaysflow",
    "~/Library/Application Support/AlwaysFlow",
    "~/Library/Logs/AlwaysFlow",
    "~/Library/Preferences/ai.alwaysflow.app.plist",
  ]

  caveats <<~EOS
    AlwaysFlow is not notarized yet. The first time you open it, macOS blocks it:
    open System Settings > Privacy & Security and click Open Anyway.
  EOS
end

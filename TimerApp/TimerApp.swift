import SwiftUI

@main
struct TimerAppApp: App {
    var body: some Scene {
        WindowGroup {
            ContentView()
        }
    }
}

struct ContentView: View {
    @State private var count = 0

    var body: some View {
        VStack(spacing: 24) {
            Text("TimerApp")
                .font(.largeTitle.bold())
            Text("built by dsh + GitHub Actions")
                .font(.footnote)
                .foregroundStyle(.secondary)
            Text(String(count))
                .font(.system(size: 64, weight: .semibold, design: .rounded))
            Button("+1") { count += 1 }
                .buttonStyle(.borderedProminent)
        }
        .padding()
    }
}

import SwiftUI
import AudioToolbox
import UIKit

// MARK: - Engine

final class TimerEngine: ObservableObject {
    @Published private(set) var remaining: TimeInterval = 300
    @Published private(set) var total: TimeInterval = 300
    @Published private(set) var running = false
    @Published private(set) var finished = false

    private var endDate: Date?
    private var ticker: Timer?

    init() {
        startTicker()
    }

    deinit {
        ticker?.invalidate()
    }

    var progress: Double {
        guard total > 0 else { return 0 }
        return max(0, min(1, 1 - remaining / total))
    }

    func configure(seconds: Int) {
        pause()
        finished = false
        total = TimeInterval(seconds)
        remaining = TimeInterval(seconds)
    }

    func toggle() {
        if running { pause() } else { start() }
    }

    func start() {
        if finished || remaining <= 0 {
            remaining = total
            finished = false
        }
        endDate = Date().addingTimeInterval(remaining)
        running = true
        UIApplication.shared.isIdleTimerDisabled = true
        startTicker()
    }

    func pause() {
        syncRemaining()
        running = false
        endDate = nil
        UIApplication.shared.isIdleTimerDisabled = false
    }

    func reset() {
        pause()
        remaining = total
        finished = false
    }

    func addTime(_ seconds: Int) {
        total += TimeInterval(seconds)
        remaining += TimeInterval(seconds)
        if remaining > 0 { finished = false }
        if running { endDate = Date().addingTimeInterval(remaining) }
    }

    private func startTicker() {
        ticker?.invalidate()
        let t = Timer(timeInterval: 0.1, repeats: true) { [weak self] _ in
            self?.tick()
        }
        RunLoop.main.add(t, forMode: .common)
        ticker = t
    }

    private func syncRemaining() {
        if let end = endDate {
            remaining = max(0, end.timeIntervalSinceNow)
        }
    }

    private func tick() {
        guard running, let end = endDate else { return }
        let left = end.timeIntervalSinceNow
        if left <= 0 {
            remaining = 0
            running = false
            finished = true
            endDate = nil
            UIApplication.shared.isIdleTimerDisabled = false
            fireAlert()
        } else {
            remaining = left
        }
    }

    private func fireAlert() {
        AudioServicesPlaySystemSound(1005)
        UINotificationFeedbackGenerator().notificationOccurred(.success)
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.7) {
            AudioServicesPlaySystemSound(1005)
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.4) {
            AudioServicesPlaySystemSound(1005)
        }
    }
}

// MARK: - Theme

private enum Palette {
    static let deep = Color(red: 0.055, green: 0.065, blue: 0.115)
    static let mid = Color(red: 0.105, green: 0.100, blue: 0.200)
    static let glowA = Color(red: 0.36, green: 0.86, blue: 0.96)
    static let glowB = Color(red: 0.46, green: 0.55, blue: 1.00)
    static let ink = Color(red: 0.04, green: 0.05, blue: 0.09)
}

// MARK: - App

@main
struct TimerAppApp: App {
    var body: some Scene {
        WindowGroup {
            ContentView()
        }
    }
}

// MARK: - Content

struct ContentView: View {
    @StateObject private var engine = TimerEngine()
    @State private var pulse = false

    private let presets: [(label: String, seconds: Int)] = [
        ("1 分", 60),
        ("3 分", 180),
        ("5 分", 300),
        ("10 分", 600),
        ("25 分", 1500)
    ]

    var body: some View {
        ZStack {
            LinearGradient(colors: [Palette.deep, Palette.mid],
                           startPoint: .top,
                           endPoint: .bottom)
                .ignoresSafeArea()

            VStack(spacing: 26) {
                header
                ring
                presetRow
                controlRow
                Spacer(minLength: 0)
            }
            .padding(.vertical, 24)
        }
        .preferredColorScheme(.dark)
    }

    private var header: some View {
        VStack(spacing: 4) {
            Text("计时器")
                .font(.title2.weight(.semibold))
                .foregroundStyle(.white)
            Text(statusText)
                .font(.caption.weight(.medium))
                .foregroundStyle(.white.opacity(0.5))
        }
    }

    private var ring: some View {
        ZStack {
            Circle()
                .stroke(Color.white.opacity(0.08), lineWidth: 18)

            Circle()
                .trim(from: 0, to: engine.progress)
                .stroke(
                    AngularGradient(colors: [Palette.glowA, Palette.glowB, Palette.glowA],
                                    center: .center),
                    style: StrokeStyle(lineWidth: 18, lineCap: .round)
                )
                .rotationEffect(.degrees(-90))
                .animation(.linear(duration: 0.1), value: engine.progress)

            VStack(spacing: 8) {
                Text(timeText)
                    .font(.system(size: 62, weight: .light, design: .rounded))
                    .monospacedDigit()
                    .foregroundStyle(.white)
                    .minimumScaleFactor(0.5)
                    .lineLimit(1)
                Text(engine.finished ? "完成" : (engine.running ? "运行中" : "就绪"))
                    .font(.footnote.weight(.medium))
                    .foregroundStyle(engine.finished ? Palette.glowA : Color.white.opacity(0.45))
            }
            .padding(.horizontal, 30)
        }
        .frame(width: 280, height: 280)
        .scaleEffect(pulse ? 1.06 : 1.0)
        .onChange(of: engine.finished) { done in
            guard done else { return }
            withAnimation(.easeInOut(duration: 0.22).repeatCount(6, autoreverses: true)) {
                pulse = true
            }
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.6) {
                pulse = false
            }
        }
    }

    private var presetRow: some View {
        HStack(spacing: 8) {
            ForEach(presets, id: \.seconds) { item in
                presetButton(label: item.label, seconds: item.seconds)
            }
        }
        .padding(.horizontal, 14)
    }

    private func presetButton(label: String, seconds: Int) -> some View {
        let active = Int(engine.total) == seconds
        return Button(action: {
            engine.configure(seconds: seconds)
        }) {
            Text(label)
                .font(.footnote.weight(.semibold))
                .lineLimit(1)
                .minimumScaleFactor(0.7)
                .padding(.vertical, 9)
                .frame(maxWidth: .infinity)
                .background(
                    Capsule().fill(active ? Color.white.opacity(0.22) : Color.white.opacity(0.07))
                )
                .foregroundStyle(active ? Color.white : Color.white.opacity(0.65))
        }
        .buttonStyle(.plain)
    }

    private var controlRow: some View {
        HStack(spacing: 20) {
            circleButton(icon: "arrow.counterclockwise", size: 58, filled: false) {
                engine.reset()
            }

            circleButton(icon: engine.running ? "pause.fill" : "play.fill", size: 86, filled: true) {
                engine.toggle()
            }

            circleButton(icon: "plus", size: 58, filled: false) {
                engine.addTime(60)
            }
        }
    }

    private func circleButton(icon: String,
                              size: CGFloat,
                              filled: Bool,
                              action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: icon)
                .font(.system(size: filled ? 30 : 19, weight: .bold))
                .frame(width: size, height: size)
                .background(
                    Circle().fill(
                        filled
                        ? AnyShapeStyle(LinearGradient(colors: [Palette.glowA, Palette.glowB],
                                                      startPoint: .topLeading,
                                                      endPoint: .bottomTrailing))
                        : AnyShapeStyle(Color.white.opacity(0.10))
                    )
                )
                .foregroundStyle(filled ? Palette.ink : Color.white)
        }
        .buttonStyle(.plain)
    }

    private var timeText: String {
        let secs = Int(engine.remaining.rounded(.up))
        let h = secs / 3600
        let m = (secs % 3600) / 60
        let s = secs % 60
        if h > 0 {
            return String(format: "%d:%02d:%02d", h, m, s)
        }
        return String(format: "%02d:%02d", m, s)
    }

    private var statusText: String {
        if engine.finished { return "时间到" }
        if engine.running { return "计时中，可切后台" }
        return "选择时长后按播放"
    }
}

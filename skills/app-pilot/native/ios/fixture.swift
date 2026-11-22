// Original disposable test fixture. No network, storage, accounts or customer data.
import UIKit

final class FixtureController: UIViewController, UITextFieldDelegate {
    private let input = UITextField()
    private let countLabel = UILabel()
    private let statusLabel = UILabel()
    private let pinchLabel = UILabel()
    private var count = 0
    private var pinchScale: CGFloat = 1
    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .systemBackground
        let scroll = UIScrollView()
        scroll.accessibilityIdentifier = "qa.scroll"
        scroll.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(scroll)
        NSLayoutConstraint.activate([
            scroll.leadingAnchor.constraint(equalTo: view.safeAreaLayoutGuide.leadingAnchor),
            scroll.trailingAnchor.constraint(equalTo: view.safeAreaLayoutGuide.trailingAnchor),
            scroll.topAnchor.constraint(equalTo: view.safeAreaLayoutGuide.topAnchor),
            scroll.bottomAnchor.constraint(equalTo: view.safeAreaLayoutGuide.bottomAnchor)
        ])
        let stack = UIStackView()
        stack.axis = .vertical
        stack.spacing = 20
        stack.translatesAutoresizingMaskIntoConstraints = false
        scroll.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.leadingAnchor.constraint(equalTo: scroll.contentLayoutGuide.leadingAnchor, constant: 24),
            stack.trailingAnchor.constraint(equalTo: scroll.contentLayoutGuide.trailingAnchor, constant: -24),
            stack.topAnchor.constraint(equalTo: scroll.contentLayoutGuide.topAnchor, constant: 20),
            stack.bottomAnchor.constraint(equalTo: scroll.contentLayoutGuide.bottomAnchor, constant: -20),
            stack.widthAnchor.constraint(equalTo: scroll.frameLayoutGuide.widthAnchor, constant: -48)
        ])
        let title = UILabel()
        title.text = "AppPilot disposable fixture"
        title.font = .preferredFont(forTextStyle: .title2)
        title.numberOfLines = 0
        title.accessibilityIdentifier = "qa.title"
        stack.addArrangedSubview(title)
        input.borderStyle = .roundedRect
        input.placeholder = "Enter Unicode text"
        input.accessibilityLabel = "QA text input"
        input.accessibilityIdentifier = "qa.text"
        input.autocorrectionType = .no
        input.spellCheckingType = .no
        input.smartQuotesType = .no
        input.smartDashesType = .no
        input.delegate = self
        input.heightAnchor.constraint(equalToConstant: 48).isActive = true
        stack.addArrangedSubview(input)
        let tap = UIButton(type: .system)
        tap.setTitle("Tap counter", for: .normal)
        tap.accessibilityIdentifier = "qa.tap"
        tap.addTarget(self, action: #selector(tapped), for: .touchUpInside)
        stack.addArrangedSubview(tap)
        countLabel.text = "Tap count: 0"
        countLabel.accessibilityIdentifier = "qa.count"
        stack.addArrangedSubview(countLabel)
        let dismiss = UIButton(type: .system)
        dismiss.setTitle("Dismiss keyboard", for: .normal)
        dismiss.accessibilityIdentifier = "qa.dismiss"
        dismiss.addTarget(self, action: #selector(dismissKeyboard), for: .touchUpInside)
        stack.addArrangedSubview(dismiss)
        statusLabel.text = "No submission"
        statusLabel.numberOfLines = 0
        statusLabel.accessibilityIdentifier = "qa.status"
        stack.addArrangedSubview(statusLabel)
        let slider = UISlider()
        slider.minimumValue = 0
        slider.maximumValue = 100
        slider.value = 50
        slider.accessibilityLabel = "QA drag slider"
        slider.accessibilityIdentifier = "qa.slider"
        stack.addArrangedSubview(slider)
        pinchLabel.text = "Pinch scale: 1.00"
        pinchLabel.textAlignment = .center
        pinchLabel.backgroundColor = .secondarySystemBackground
        pinchLabel.isUserInteractionEnabled = true
        pinchLabel.isAccessibilityElement = true
        pinchLabel.accessibilityIdentifier = "qa.pinch"
        pinchLabel.heightAnchor.constraint(equalToConstant: 180).isActive = true
        pinchLabel.addGestureRecognizer(UIPinchGestureRecognizer(target: self, action: #selector(pinched(_:))))
        stack.addArrangedSubview(pinchLabel)
        for index in 1...20 {
            let row = UILabel()
            row.text = "Scrollable fixture row \(index)"
            row.accessibilityIdentifier = "qa.row.\(index)"
            row.heightAnchor.constraint(equalToConstant: 44).isActive = true
            stack.addArrangedSubview(row)
        }
    }
    @objc private func tapped() { count += 1; countLabel.text = "Tap count: \(count)" }
    @objc private func dismissKeyboard() { view.endEditing(true) }
    @objc private func pinched(_ gesture: UIPinchGestureRecognizer) {
        if gesture.state == .changed || gesture.state == .ended {
            pinchScale *= gesture.scale
            gesture.scale = 1
            pinchLabel.text = String(format: "Pinch scale: %.2f", Double(pinchScale))
        }
    }
    func textFieldShouldReturn(_ textField: UITextField) -> Bool {
        statusLabel.text = "Submitted: " + (textField.text ?? "")
        textField.resignFirstResponder()
        return true
    }
}

final class FixtureSceneDelegate: UIResponder, UIWindowSceneDelegate {
    var window: UIWindow?
    func scene(_ scene: UIScene, willConnectTo session: UISceneSession, options connectionOptions: UIScene.ConnectionOptions) {
        guard let windowScene = scene as? UIWindowScene else { return }
        let window = UIWindow(windowScene: windowScene)
        window.rootViewController = FixtureController()
        window.makeKeyAndVisible()
        self.window = window
    }
}

@main
final class FixtureApp: UIResponder, UIApplicationDelegate {
    func application(_ application: UIApplication, didFinishLaunchingWithOptions options: [UIApplication.LaunchOptionsKey: Any]?) -> Bool { true }
    func application(_ application: UIApplication, configurationForConnecting session: UISceneSession, options: UIScene.ConnectionOptions) -> UISceneConfiguration {
        let configuration = UISceneConfiguration(name: "Default Configuration", sessionRole: session.role)
        configuration.delegateClass = FixtureSceneDelegate.self
        return configuration
    }
}

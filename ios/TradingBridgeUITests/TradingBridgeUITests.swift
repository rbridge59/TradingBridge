import XCTest

final class TradingBridgeUITests: XCTestCase {
    /// Signs in, places a practice order and opens every page. Needs a server with demo prices.
    func testSignInAndBuy() throws {
        let environment = ProcessInfo.processInfo.environment
        guard let server = environment["TB_TEST_SERVER"] else {
            throw XCTSkip("Set TB_TEST_SERVER to test against a server")
        }
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launch()

        let signOut = app.buttons["Sign out"]
        if app.tabBars.buttons["Portfolio"].waitForExistence(timeout: 2) {
            app.tabBars.buttons["Portfolio"].tap()
            signOut.tap()
        }
        let address = app.textFields["server"]
        XCTAssertTrue(address.waitForExistence(timeout: 10))
        address.tap()
        if let old = address.value as? String, old.hasPrefix("http") {
            address.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: old.count))
        }
        address.typeText(server)
        let password = app.secureTextFields["password"]
        password.tap()
        password.typeText((environment["TB_TEST_PASSWORD"] ?? "") + "\n")

        XCTAssertTrue(app.navigationBars["What to do today"].waitForExistence(timeout: 20))
        let buy = app.buttons["Buy with practice money"].firstMatch
        XCTAssertTrue(buy.waitForExistence(timeout: 20))
        capture("1-today")
        buy.tap()
        let place = app.buttons["Place practice order"]
        XCTAssertTrue(place.waitForExistence(timeout: 5))
        capture("2-buy")
        place.tap()
        XCTAssertTrue(app.staticTexts["Order waiting"].firstMatch.waitForExistence(timeout: 10))

        app.tabBars.buttons["Portfolio"].tap()
        XCTAssertTrue(app.staticTexts["Total value"].waitForExistence(timeout: 10))
        capture("3-portfolio")
        app.tabBars.buttons["Shares"].tap()
        XCTAssertTrue(app.navigationBars["All shares"].waitForExistence(timeout: 10))
        capture("4-shares")
        app.buttons["Emerging shares"].firstMatch.tap()
        XCTAssertTrue(app.navigationBars["Emerging shares"].waitForExistence(timeout: 10))
        capture("4-emerging")
        app.navigationBars.buttons.firstMatch.tap()
        XCTAssertTrue(app.navigationBars["All shares"].waitForExistence(timeout: 10))
        app.buttons["Jumps and breakouts"].firstMatch.tap()
        XCTAssertTrue(app.navigationBars["Jumps and breakouts"].waitForExistence(timeout: 10))
        XCTAssertTrue(app.staticTexts["Do breakouts keep going?"].exists || scroll(app, to: "Do breakouts keep going?"))
        capture("4-scan")
        app.navigationBars.buttons.firstMatch.tap()
        XCTAssertTrue(app.navigationBars["All shares"].waitForExistence(timeout: 10))
        app.cells.buttons.element(boundBy: 2).tap()
        XCTAssertTrue(app.staticTexts["Ranking"].waitForExistence(timeout: 10))
        capture("5-share")
        XCTAssertTrue(app.staticTexts["Conviction"].exists || scroll(app, to: "Conviction"))
        capture("5-claude")
        app.tabBars.buttons["Track record"].tap()
        XCTAssertTrue(app.navigationBars["Do they work?"].waitForExistence(timeout: 10))
        app.swipeUp(velocity: .fast)
        capture("6-record")
    }

    private func scroll(_ app: XCUIApplication, to text: String) -> Bool {
        for _ in 0..<5 {
            app.swipeUp()
            if app.staticTexts[text].exists { return true }
        }
        return false
    }

    private func capture(_ name: String) {
        let attachment = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        attachment.name = name
        attachment.lifetime = .keepAlways
        add(attachment)
    }
}

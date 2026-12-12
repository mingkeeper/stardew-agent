using System.Reflection;

var bridge = Assembly.LoadFrom(Path.GetFullPath(args.Single()));
var social = bridge.GetType("AgentControl.SocialWorld", throwOnError: true)!;
var classify = social.GetMethod("WizardLetterStatus", BindingFlags.NonPublic | BindingFlags.Static)!;
const string Letter = "wizardJunimoNote";
string[] absent = { "otherLetter" };
string[] present = { "otherLetter", Letter };
(string[] Received, string[] Mailbox, string[] Pending, string? Expected)[] cases =
{
    (absent, absent, absent, "none"),
    (absent, absent, present, "scheduled"),
    (absent, present, present, "mailbox"),
    (present, present, present, "read"),
    (absent, absent, new[] { Letter + "%&NL&%" }, null),
};
foreach (var test in cases)
{
    var result = classify.Invoke(null, new object[] { test.Received, test.Mailbox, test.Pending });
    if (!Equals(test.Expected, result))
        throw new InvalidOperationException($"Expected {test.Expected}, observed {result}");
}
Console.WriteLine($"{cases.Length} production wizard letter cases passed");

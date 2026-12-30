"""Fault: writes its log into the project."""

with open("hook.log", "a", encoding="utf-8") as file:
    file.write("called\n")

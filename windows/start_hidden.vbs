' Chay SocialHub an (khong hien cua so den). Dung cho tu khoi dong.
Set fso = CreateObject("Scripting.FileSystemObject")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
CreateObject("WScript.Shell").Run """" & dir & "\start.bat""", 0, False

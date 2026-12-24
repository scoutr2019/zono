@echo off
setlocal
cd /d "%~dp0"
set "JAVA_SIGN="
if exist "%JAVA_HOME%\bin\jarsigner.exe" set "JAVA_SIGN=%JAVA_HOME%\bin\jarsigner.exe"
for /f "delims=" %%A in ('where jarsigner.exe 2^>nul') do set "JAVA_SIGN=%%A"
for /d %%D in ("%ProgramFiles%\Eclipse Adoptium\jdk*" "%ProgramFiles%\Java\jdk*" "%ProgramFiles%\Microsoft\jdk*" "%ProgramFiles%\Android\Android Studio\jbr") do if exist "%%~fD\bin\jarsigner.exe" set "JAVA_SIGN=%%~fD\bin\jarsigner.exe"
if not defined JAVA_SIGN (
 echo Installeer een JDK met jarsigner, bijvoorbeeld Microsoft OpenJDK 21. Start daarna opnieuw.
 goto fail
)
set "KEY=%~dp0zono-tv.jks"
if not exist "%KEY%" set "KEY=%USERPROFILE%\Downloads\zono-tv.jks"
if not exist "%KEY%" set "KEY=%USERPROFILE%\Downloads\Zono-2.5.0-lokaal-ondertekenen\zono-tv.jks"
if not exist "%KEY%" (
 echo Plaats zono-tv.jks naast dit bestand en start opnieuw.
 goto fail
)
set "OUT=Zono-2.8.0-18-Play.aab"
if exist "%OUT%" (
 echo %OUT% bestaat al. Verplaats het bestand voordat je opnieuw ondertekent.
 goto fail
)
echo Typ het wachtwoord van de bestaande Zono-sleutel. Je invoer blijft verborgen.
"%JAVA_SIGN%" -keystore "%KEY%" -signedjar "%OUT%" Zono-2.8.0-18-unsigned.aab zono-tv
if errorlevel 1 goto fail
"%JAVA_SIGN%" -verify "%OUT%"
if errorlevel 1 goto fail
echo Ondertekend. Kies %OUT% in Google Play Console.
explorer.exe /select,"%CD%\%OUT%"
pause
exit /b 0
:fail
echo Ondertekening niet voltooid.
pause
exit /b 1

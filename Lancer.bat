@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title Stream Deck mobile
rem Version de Python installée si elle manque : dernière version STABLE, mise à jour par app\outils\paquet.py.
set "PYVER=3.15"
rem Lance le serveur sans fenêtre : une icône apparaît en bas à droite (clic droit > Quitter).
rem Pour voir les messages dans une console (dépannage) : app\outils\Lancer-avec-console.bat
rem Si Python manque : ouvre un guide et propose de l'installer avec winget (l'installeur de Windows).

call :trouver
if defined PYW goto lancer

echo.
echo  ==============================================================
echo    Stream Deck mobile a besoin de Python (gratuit et officiel)
echo  ==============================================================
echo.
echo  Python n'est pas installé sur ce PC.
echo  Un guide vient de s'ouvrir dans ton navigateur pour t'accompagner pas à pas.
start "" "%~dp0app\aide\installer-python.html"
where winget >nul 2>nul
if errorlevel 1 goto manuel

echo.
echo  Je peux le télécharger et l'installer maintenant : Python %PYVER%, version stable
echo  officielle de python.org, via winget, l'installeur intégré à Windows.
echo  Environ 30 Mo, 1 à 3 minutes.
echo.
set "REP="
set /p "REP= Installer Python maintenant ? (O = oui, N = non) : "
if /i "%REP%"=="O" goto auto
if /i "%REP%"=="OUI" goto auto
goto manuel

:auto
echo.
echo  - Si winget demande d'accepter des conditions : tape Y puis Entrée.
echo  - Si Windows demande une autorisation : clique sur Oui.
echo  Ne ferme pas cette fenêtre pendant l'installation.
echo.
winget install --id Python.Python.%PYVER% --exact --source winget
call :trouver
if defined PYW goto installe
echo.
echo  Python n'est pas encore détecté. Si l'installation s'est bien terminée,
echo  ferme cette fenêtre et relance Lancer.bat. Sinon, installe-le à la main :
goto manuel

:installe
echo.
echo  Python est installé. Lancement du Stream Deck...
echo  Une icône apparaît en bas à droite de l'écran et la page s'ouvre dans ton navigateur.
timeout /t 4 >nul 2>nul
goto lancer

:manuel
echo.
echo  Installation à la main (5 minutes) :
echo    1. Sur la page python.org qui s'ouvre, clique sur le bouton jaune « Download Python ».
echo    2. Ouvre le fichier téléchargé.
echo    3. IMPORTANT : coche « Add python.exe to PATH » en bas de la première fenêtre.
echo    4. Clique sur « Install Now », puis sur « Close » à la fin.
echo    5. Relance Lancer.bat.
echo  Le guide ouvert dans ton navigateur montre chaque étape en images.
start "" "https://www.python.org/downloads/"
echo.
pause
exit /b

:lancer
start "" "%PYW%" %PYA% "%~dp0app\server.py" %*
exit /b


rem ---- Cherche Python sans rien exécuter : PATH, lanceur py, dossiers d'installation habituels, Anaconda ----
:trouver
set "PYW="
set "PYA="
for %%X in (pyw.exe) do if not "%%~$PATH:X"=="" set "PYW=%%~$PATH:X"
if defined PYW set "PYA=-3"
if defined PYW exit /b
for %%X in (pythonw.exe) do if not "%%~$PATH:X"=="" set "PYW=%%~$PATH:X"
if defined PYW exit /b
for %%V in (320 319 318 317 316 315 314 313 312 311 310 39 38) do if not defined PYW if exist "%LOCALAPPDATA%\Programs\Python\Python%%V\pythonw.exe" set "PYW=%LOCALAPPDATA%\Programs\Python\Python%%V\pythonw.exe"
for %%V in (320 319 318 317 316 315 314 313 312 311 310 39 38) do if not defined PYW if exist "%ProgramFiles%\Python%%V\pythonw.exe" set "PYW=%ProgramFiles%\Python%%V\pythonw.exe"
for %%D in ("%ProgramData%\Anaconda3" "%USERPROFILE%\anaconda3" "%LOCALAPPDATA%\anaconda3" "%ProgramData%\miniconda3" "%USERPROFILE%\miniconda3") do if not defined PYW if exist "%%~D\pythonw.exe" set "PYW=%%~D\pythonw.exe"
exit /b

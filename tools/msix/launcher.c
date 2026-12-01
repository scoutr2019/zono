/* Zono.exe in the Microsoft Store package: starts Zono (runtime\pythonw.exe app.py) from the package folder.
 * The Store installs Zono unpacked in a read-only folder, so nothing is extracted first (the normal Zono.exe does
 * that). Built with mingw-w64 by tools/build_msix.py. */
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#include <windows.h>
#include <wchar.h>

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE previous, PWSTR arguments, int show) {
    wchar_t folder[32768], python[32768], line[65536];
    DWORD length = GetModuleFileNameW(NULL, folder, 32768);
    if (length == 0 || length >= 32768) return 1;
    wchar_t *slash = wcsrchr(folder, L'\\');
    if (slash) *slash = 0;
    swprintf(python, 32768, L"%ls\\runtime\\pythonw.exe", folder);
    swprintf(line, 65536, L"\"%ls\" -E -s -B \"%ls\\app.py\"", python, folder);
    STARTUPINFOW start = { sizeof start };
    PROCESS_INFORMATION process;
    if (!CreateProcessW(python, line, NULL, NULL, FALSE, 0, NULL, folder, &start, &process)) {
        MessageBoxW(NULL, L"Zono could not start. Please reinstall Zono from the Microsoft Store.", L"Zono",
                    MB_ICONERROR);
        return 1;
    }
    WaitForSingleObject(process.hProcess, INFINITE);  /* the Store edition ends when Zono ends */
    DWORD code = 0;
    GetExitCodeProcess(process.hProcess, &code);
    CloseHandle(process.hThread);
    CloseHandle(process.hProcess);
    return (int)code;
}

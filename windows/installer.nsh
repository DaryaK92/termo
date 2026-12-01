; The server is installed for all users. Data in ProgramData is deliberately
; retained across upgrades and uninstallations.
!macro customInit
  IfFileExists "$INSTDIR\resources\service\TermoService.exe" 0 termo_no_old_service
    nsExec::ExecToStack '"$INSTDIR\resources\service\TermoService.exe" --stop'
    Pop $0
    Pop $1
    ${If} $0 != 0
      MessageBox MB_OK|MB_ICONSTOP "Не удалось остановить существующую службу Термо. Закройте сервер и повторите установку." /SD IDOK
      Abort
    ${EndIf}
  termo_no_old_service:
!macroend

!macro customInstall
  nsExec::ExecToStack '"$INSTDIR\resources\backend\TermoBackend.exe" --initialize'
  Pop $0
  Pop $1
  ${If} $0 != 0
    MessageBox MB_OK|MB_ICONSTOP "Не удалось подготовить папку данных сервера. Установите программу от имени администратора." /SD IDOK
    Abort
  ${EndIf}

  ; Limit the inbound rule to the backend executable, the local subnet, and
  ; private/domain network profiles. No rule is opened for public networks.
  nsExec::ExecToStack '"$SYSDIR\netsh.exe" advfirewall firewall delete rule name="Termo Catalog Server"'
  Pop $0
  Pop $1
  nsExec::ExecToStack '"$SYSDIR\netsh.exe" advfirewall firewall add rule name="Termo Catalog Server" dir=in action=allow protocol=TCP program="$INSTDIR\resources\backend\TermoBackend.exe" profile=private,domain remoteip=localsubnet'
  Pop $0
  Pop $1
  ${If} $0 != 0
    MessageBox MB_OK|MB_ICONEXCLAMATION "Не удалось настроить брандмауэр. Разрешите доступ к серверу из доверенной локальной сети вручную." /SD IDOK
  ${EndIf}

  nsExec::ExecToStack '"$INSTDIR\resources\service\TermoService.exe" --install'
  Pop $0
  Pop $1
  ${If} $0 != 0
    MessageBox MB_OK|MB_ICONSTOP "Не удалось установить или запустить службу Термо. Проверьте права администратора и повторите установку." /SD IDOK
    Abort
  ${EndIf}
!macroend

!macro customUnInstall
  IfFileExists "$INSTDIR\resources\service\TermoService.exe" 0 termo_no_service
    nsExec::ExecToStack '"$INSTDIR\resources\service\TermoService.exe" --remove'
    Pop $0
    Pop $1
    ${If} $0 != 0
      MessageBox MB_OK|MB_ICONSTOP "Не удалось остановить или удалить службу Термо. Повторите удаление от имени администратора." /SD IDOK
      Abort
    ${EndIf}
  termo_no_service:
  nsExec::ExecToStack '"$SYSDIR\netsh.exe" advfirewall firewall delete rule name="Termo Catalog Server"'
  Pop $0
  Pop $1
!macroend

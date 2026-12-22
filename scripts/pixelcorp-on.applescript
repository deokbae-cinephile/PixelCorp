-- pixelcorp on: 더블클릭하면 터미널을 열어 서버를 모두 켜고(이미 켜져 있으면 상태만 보이고) 대시보드를 엽니다.
-- 이 파일이 원본이고, 프로젝트 맨 위의 "PixelCorp on.app"은 ./scripts/install-launcher.sh 가 이 파일로 만든 것입니다.

-- 앱은 프로젝트 폴더 바로 아래에 있다: 그 폴더의 실행 명령을 쓴다 (어느 경로에 받아도 그대로 돌게)
set appPath to POSIX path of (path to me)
set runner to do shell script "cd " & quoted form of appPath & "/.. && pwd"
set runner to runner & "/scripts/pixelcorp"

-- 앱을 응용 프로그램 폴더 등으로 옮겼으면 setup.sh가 등록한 명령(~/.local/bin/pixelcorp)을 쓴다
try
	do shell script "test -x " & quoted form of runner
on error
	set runner to (POSIX path of (path to home folder)) & ".local/bin/pixelcorp"
	try
		do shell script "test -x " & quoted form of runner
	on error
		display dialog "PixelCorp 프로젝트를 찾지 못했어요. 프로젝트 폴더에서 ./scripts/setup.sh 를 먼저 실행해 주세요." buttons {"확인"} default button 1 with icon caution
		return
	end try
end try

tell application "Terminal"
	activate
	do script (quoted form of runner) & " on && " & (quoted form of runner) & " open"
end tell

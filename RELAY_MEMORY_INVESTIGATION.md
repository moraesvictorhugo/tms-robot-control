# Crescimento de memória durante a navegação com o relay

Investigação em bancada em 27 de novembro de 2026. Correção do relay no commit `633d2bb`, branch `fix/skip-neuronavigation-relay-echo` do `tms-robot-control`.

## Sintoma e ambiente

No PC com Windows 11 e RTX 5060 Ti, a memória privada do InVesalius crescia durante a navegação com `--remote-host`, inclusive com o tracking do robô desligado e a bobina parada no alvo. A subida cessava ao pausar a navegação. A execução usava Python 3.12.16, VTK 9.3.0 e a Polaris. A comparação principal usou `sleep_nav = 0.01` e a preferência de renderização de volume em GPU.

A memória privada comprometida mede o compromisso de memória exclusivo do processo. A memória residente mede o que está em RAM naquele momento. As tabelas registram a diferença entre a primeira e a última amostra de cada janela.

## Como os testes isolaram o problema

| Condição, com a bobina no alvo | Duração | Variação da memória privada do InVesalius | Variação da memória residente |
| --- | ---: | ---: | ---: |
| Navegação local, sem `--remote-host`, volume em CPU | 61 s | −4,95 MiB | −4,64 MiB |
| Navegação local, sem `--remote-host`, volume em GPU | 61 s | +2,67 MiB | −0,51 MiB |
| Navegação remota em GPU, com relay e `main_loop`, tracking desligado | 61 s | **+3,26 GiB** | +753,45 MiB |
| Navegação remota em GPU, com relay e `main_loop` encerrado | 61 s | **+2,76 GiB** | +640,88 MiB |

No último teste, a mesma instância ficou estável por 47 segundos em repouso, com o relay conectado e o `main_loop` já fechado. A subida começou quando a navegação foi retomada. Isso permitiu investigar o tráfego entre o InVesalius e o relay sem envolver o processo do robô.

### Teste causal com eco ligado, desligado e religado

Um relay temporário executou os mesmos handlers do servidor normal em uma porta local isolada. Na mesma instância do InVesalius, com a Polaris navegando, a bobina no alvo e o `main_loop` fechado, o único controle alternado foi a devolução das mensagens ao remetente. Cada janela começou quatro segundos após a definição do modo.

| Fase | Duração | Eventos recebidos pelo relay | Retransmissões para o remetente | Variação da memória privada | Variação da memória residente |
| --- | ---: | ---: | ---: | ---: | ---: |
| Eco ligado | 25,34 s | 11.163 | 22.326 | **+1.444,62 MiB** | +338,14 MiB |
| Eco desligado | 25,35 s | 12.414 | 0 | **−0,43 MiB** | +0,03 MiB |
| Eco religado | 25,33 s | 12.318 | 24.636 | **+1.583,20 MiB** | +357,38 MiB |

O relay recebeu mais eventos na fase sem eco, e a memória ficou estável. A subida voltou ao religar o eco. Essa reversão identifica a entrega das próprias mensagens ao InVesalius como o gatilho do crescimento nas condições medidas.

## Causa no fluxo de mensagens

Na versão anterior, o relay recebia `from_neuronavigation` e emitia dois eventos, `to_robot` e `to_external_controller`. As emissões eram broadcasts do Socket.IO, que incluem a sessão que enviou a mensagem. Assim, cada evento da navegação podia voltar duas vezes ao próprio InVesalius, inclusive quando o robô estava desconectado.

O InVesalius usa `to_neuronavigation` para receber mensagens destinadas a ele. O cliente Engine.IO inicia uma thread para processar cada mensagem recebida antes de a camada Socket.IO decidir se há um handler para o evento. O eco, portanto, gera trabalho no processo do InVesalius mesmo quando o evento é descartado pela camada de aplicação.

A origem exata das alocações retidas na navegação real segue em aberto. Um replay isolado de 30 mil mensagens pelo cliente real criou 30 mil threads com OpenGL da NVIDIA e reteve apenas 0,22 MiB. O Windows exigiu privilégios de administrador para coletar eventos de criação de threads via ETW durante o teste real. O resultado decisivo foi a reversão da subida ao alternar o eco.

### Relação com a correção anterior das fatias 2D

O commit `d34b09a7` do InVesalius tratou outro gatilho, a criação repetida de threads pelos filtros VTK que processam as fatias. Esse caso está documentado em `MEMORY_LEAK_INVESTIGATION.md` no repositório `invesalius3`. A correção dos filtros já estava presente durante os testes deste relatório. O eco do relay é um caminho adicional de trabalho, e os dados atuais deixam em aberto se os dois casos retêm memória pelo mesmo mecanismo nativo.

## Correção e teste de regressão

Em [relay_server.py](relay_server.py#L42), as duas emissões de `from_neuronavigation` passaram a usar `skip_sid=sid`. Esse parâmetro do Socket.IO exclui a sessão remetente da lista de destinatários. O robô e o controlador recebem os eventos pelas respectivas conexões.

O [teste de regressão](tests/test_relay_server.py) registra três sessões no gerenciador real do Socket.IO. Ele confere o conteúdo e os destinatários dos dois eventos. O teste detectou o eco no código anterior e passou com o commit `633d2bb`. Pode ser repetido na pasta do `tms-robot-control`, com a `.venv` já preparada.

```powershell
& .\.venv\Scripts\python.exe -B -m unittest discover -s tests -p test_relay_server.py -v
```

## Validação em bancada com o relay corrigido

A validação usou o relay normal na porta 5000, o `main_loop` ativo, o InVesalius com `--remote-host http://127.0.0.1:5000` e a Polaris com a bobina no alvo. Foi confirmada a preferência GPU e `sleep_nav = 0.01`.

| Fase | Duração | Variação da memória privada do InVesalius | Variação da memória residente |
| --- | ---: | ---: | ---: |
| Navegação com tracking do robô desligado | 68,40 s | **−7,62 MiB** | −2,35 MiB |
| Navegação com tracking do robô ligado | 72,92 s | **−9,59 MiB** | −9,53 MiB |

Entre a leitura anterior à ativação do tracking e a primeira amostra com tracking ativo, a memória privada subiu 42,70 MiB. Durante a janela ativa, ela recuou 9,59 MiB. Nessa mesma janela, a memória privada do relay variou −0,03 MiB e a do `main_loop` variou +1,05 MiB.

O crescimento de vários GiB por minuto deixou de se repetir nas duas janelas de bancada. A validação cobre as durações acima e as condições registradas.

## Reversão

No repositório `tms-robot-control`, o commit funcional pode ser revertido com `git revert 633d2bb`. Após a reversão, reinicie o relay com a navegação e o tracking pausados e confirme a reconexão dos clientes antes de retomar a bancada.
